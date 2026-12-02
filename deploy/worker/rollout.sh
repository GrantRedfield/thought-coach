#!/bin/bash
# Ship new worker code: build the image in AWS, then park any running worker so the next review
# starts on the new image (a running worker keeps the image it started with). Optionally re-review
# games afterwards.
#
# Which one to use:
#   --pages     the release changes how pages LOOK or read (layout, wording, a chart): every player's pages are rebuilt
#               from their saved reviews. One short job per player, no engine pass. Use this by default.
#   --everyone  the release changes what is MEASURED and stored with a review (a new fact about each move): every game
#               is reviewed again. Slow, and it grows with every game ever played: only when the stored report must change.
#
#   deploy/worker/rollout.sh                      build + park
#   deploy/worker/rollout.sh --pages              ... and rebuild every player's pages from their saved reviews
#   deploy/worker/rollout.sh lucidchess ID1 ID2   ... and re-review those games of that player
#   deploy/worker/rollout.sh --everyone            ... and re-review every finished game of every player, so
#                                                  nobody is left on pages made by older code
#
# Run `cdk deploy` first: the build uses the source it uploads. Names come from
# deploy/cdk/outputs.json (written by `cdk deploy --outputs-file outputs.json`).
set -euo pipefail
cd "$(dirname "$0")/../cdk"
out() { python -c "import json,sys; print(json.load(open('outputs.json'))['ThoughtCoach'][sys.argv[1]])" "$1"; }
PROJECT=$(out WorkerBuildProject)
GROUP=$(out WorkerGroup)
# Re-reviews go to the backfill queue: games just played always come first.
QUEUE=$(out BackfillQueue)
BURST=$(out BurstGroup)

BUILD=$(aws codebuild start-build --project-name "$PROJECT" --query build.id --output text)
echo "building $BUILD"
while :; do
  STATUS=$(aws codebuild batch-get-builds --ids "$BUILD" --query 'builds[0].buildStatus' --output text)
  [ "$STATUS" != IN_PROGRESS ] && break
  sleep 20
done
echo "build: $STATUS"
[ "$STATUS" = SUCCEEDED ] || exit 1

# A game someone has just played comes first: wait (up to 15 minutes) until none is waiting or being reviewed, so
# parking the workers doesn't stop a player's review halfway. (A stopped review only comes back to the queue half an
# hour later: on 1 December 2026 a release did exactly that to a new player's game.)
FRESH=$(aws sqs list-queues --queue-name-prefix ThoughtCoach-Reviews --query 'QueueUrls[0]' --output text 2>/dev/null || echo None)
if [ -n "$FRESH" ] && [ "$FRESH" != None ]; then
  for i in $(seq 90); do
    BUSY=$(aws sqs get-queue-attributes --queue-url "$FRESH" --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible \
      --query 'Attributes.[ApproximateNumberOfMessages,ApproximateNumberOfMessagesNotVisible]' --output text | tr -d '\r' | awk '{print $1 + $2}')
    [ "${BUSY:-0}" = 0 ] && break
    [ "$i" = 1 ] && echo "waiting for $BUSY fresh review(s) to finish before parking"
    sleep 10
  done
fi

# From here until a server is back, anyone waiting on a review is told the servers are being updated (the waiting page
# shows it and adds it to the time left). The notice ends by itself after six minutes whatever happens to this script.
DATA=$(out DataBucket)
NOTICE=$(mktemp)
python -c "import json,time; print(json.dumps({'until': time.time() + 360, 'message': 'The review servers are being updated right now.'}))" > "$NOTICE"
aws s3 cp "$NOTICE" "s3://$DATA/maintenance.json" --content-type application/json --only-show-errors || true
rm -f "$NOTICE"

# Park every worker, the warm one and any spot servers still about from an earlier backlog: a
# running worker keeps the image it started with. Scale both to 0 and wait until none is in service
# (a review in progress goes back on the queue and is picked up again by the next start).
for G in "$GROUP" "$BURST"; do
  aws autoscaling set-desired-capacity --auto-scaling-group-name "$G" --desired-capacity 0
done
for _ in $(seq 90); do
  N=0
  for G in "$GROUP" "$BURST"; do
    N=$(( N + $(aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names "$G" \
      --query 'length(AutoScalingGroups[0].Instances)' --output text) ))
  done
  [ "$N" = 0 ] && break
  sleep 10
done
# The warm server leaves the group's list as soon as it is told to stop, while its worker is still running for a
# few seconds: wait until it has really stopped, or it takes the first re-queued game on the old image.
for _ in $(seq 60); do
  BUSY=$(aws autoscaling describe-warm-pool --auto-scaling-group-name "$GROUP"     --query "length(Instances[?LifecycleState!='Warmed:Stopped'])" --output text 2>/dev/null || echo 0)
  [ "$BUSY" = 0 ] || [ "$BUSY" = None ] && break
  sleep 10
done
echo "workers parked"
# Servers start again on the next game sent in (about two minutes): the notice stays for that long, then goes.
NOTICE=$(mktemp)
python -c "import json,time; print(json.dumps({'until': time.time() + 150, 'message': 'The review servers have just been updated and are starting again.'}))" > "$NOTICE"
aws s3 cp "$NOTICE" "s3://$DATA/maintenance.json" --content-type application/json --only-show-errors || true
rm -f "$NOTICE"

if [ "${1:-}" = "--pages" ]; then
  SITE=$(out SiteBucket)
  COUNT=0
  # one job per player with at least one review (status/<player>/<game>.json)
  for USER_ID in $(aws s3api list-objects-v2 --bucket "$SITE" --prefix status/ --query 'Contents[].Key' --output text | tr '\t' '\n' | tr -d '\r' | grep -E '^status/[^/]+/[^/]+\.json$' | cut -d/ -f2 | sort -u); do
    aws sqs send-message --queue-url "$QUEUE" --message-body "{\"type\": \"pages\", \"user\": \"$USER_ID\"}" --query MessageId --output text >/dev/null
    COUNT=$((COUNT + 1))
  done
  echo "queued page rebuilds for $COUNT players"
  aws autoscaling set-desired-capacity --auto-scaling-group-name "$GROUP" --desired-capacity 1
  WANT=$(( (COUNT + 9) / 10 - 1 )); [ $WANT -gt 8 ] && WANT=8; [ $WANT -lt 0 ] && WANT=0
  if [ $WANT -gt 0 ]; then aws autoscaling set-desired-capacity --auto-scaling-group-name "$BURST" --desired-capacity $WANT; fi
  echo "worker started (+$WANT spot)"
elif [ "${1:-}" = "--everyone" ]; then
  SITE=$(out SiteBucket)
  COUNT=0
  # status/<player>/<game>.json holds each review's state: only finished ones are redone
  # (carriage returns are stripped: on Windows the list's last line carries one, which used to skip the last game;
  # and only status/<player>/<game>.json counts, never a stray file at the top)
  for KEY in $(aws s3api list-objects-v2 --bucket "$SITE" --prefix status/ --query 'Contents[].Key' --output text | tr '\t' '\n' | tr -d '\r' | grep -E '^status/[^/]+/[^/]+\.json$'); do
    USER_ID=$(echo "$KEY" | cut -d/ -f2); GID=$(basename "$KEY" .json)
    STATE=$(aws s3 cp "s3://$SITE/$KEY" - 2>/dev/null | python -c "import json,sys; print(json.load(sys.stdin).get('state',''))" 2>/dev/null || true)
    [ "$STATE" = done ] || continue
    aws sqs send-message --queue-url "$QUEUE" --message-body "{\"game_id\": \"$GID\", \"user\": \"$USER_ID\"}"       --query MessageId --output text >/dev/null
    COUNT=$((COUNT + 1))
  done
  echo "queued $COUNT games for every player"
  aws autoscaling set-desired-capacity --auto-scaling-group-name "$GROUP" --desired-capacity 1
  WANT=$(( (COUNT + 3) / 4 - 1 )); [ $WANT -gt 3 ] && WANT=3; [ $WANT -lt 0 ] && WANT=0
  if [ $WANT -gt 0 ]; then aws autoscaling set-desired-capacity --auto-scaling-group-name "$BURST" --desired-capacity $WANT; fi
  echo "worker started (+$WANT spot)"
elif [ $# -ge 2 ]; then
  USER_ID=$1; shift
  for GID in "$@"; do
    aws sqs send-message --queue-url "$QUEUE" --message-body "{\"game_id\": \"$GID\", \"user\": \"$USER_ID\"}" \
      --query MessageId --output text >/dev/null
    echo "queued $GID"
  done
  aws autoscaling set-desired-capacity --auto-scaling-group-name "$GROUP" --desired-capacity 1
  # A backlog also gets spot servers: one per 4 games beyond the warm server's, at most 3.
  WANT=$(( ($# + 3) / 4 - 1 )); [ $WANT -gt 3 ] && WANT=3; [ $WANT -lt 0 ] && WANT=0
  if [ $WANT -gt 0 ]; then aws autoscaling set-desired-capacity --auto-scaling-group-name "$BURST" --desired-capacity $WANT; fi
  echo "worker started (+$WANT spot)"
fi
