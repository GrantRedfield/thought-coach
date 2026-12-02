#!/bin/bash
# Tell players who are waiting on a review that the servers are being looked after, for longer than a release takes.
#
#   deploy/worker/maintenance.sh on 30                       a notice for the next 30 minutes
#   deploy/worker/maintenance.sh on 45 "We are moving the review servers."
#   deploy/worker/maintenance.sh off                         take it down now
#
# The waiting page shows the message, says the game is safe and will be reviewed by itself, and adds the time left to
# its countdown. The admin page says when a notice is showing. Names come from deploy/cdk/outputs.json.
set -euo pipefail
cd "$(dirname "$0")/../cdk"
DATA=$(python -c "import json; print(json.load(open('outputs.json'))['ThoughtCoach']['DataBucket'])")
if [ "${1:-}" = off ]; then
  aws s3 rm "s3://$DATA/maintenance.json" --only-show-errors
  echo "notice off"
elif [ "${1:-}" = on ]; then
  MIN=${2:-30}; MSG=${3:-The review servers are being looked after right now.}
  F=$(mktemp)
  MIN="$MIN" MSG="$MSG" python -c "import json,os,time; print(json.dumps({'until': time.time() + 60 * float(os.environ['MIN']), 'message': os.environ['MSG']}))" > "$F"
  aws s3 cp "$F" "s3://$DATA/maintenance.json" --content-type application/json --only-show-errors
  rm -f "$F"
  echo "notice on for $MIN minutes: $MSG"
else
  echo "usage: maintenance.sh on [minutes] [message] | off"; exit 1
fi
