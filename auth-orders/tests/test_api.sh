#!/bin/bash
# Tests the real API from end to end. Run it in AWS CloudShell, from the repository folder,
# after deploy_api.py, with the values that it printed:
#   bash auth-orders/tests/test_api.sh <API_URL> <USER_POOL_ID> <CLIENT_ID>
# It creates two temporary users and removes them, and its order, at the end.

API=$1; POOL=$2; CLIENT=$3
if [ -z "$CLIENT" ]; then echo "Usage: $0 <API_URL> <USER_POOL_ID> <CLIENT_ID>"; exit 1; fi
export AWS_DEFAULT_REGION=us-east-1

RUN=$(date +%s)
USER_A="a$RUN@example.com"; USER_B="b$RUN@example.com"
PASS="Test-$RUN-$RANDOM"
FAILED=0
ID=""

cleanup() {
  if [ -n "$ID" ]; then   # already deleted, unless the run was interrupted
    curl -s -o /dev/null -X DELETE "$API/orders/$ID" -H "Authorization: $TOKEN_A"
  fi
  for user in "$USER_A" "$USER_B"; do
    aws cognito-idp admin-delete-user --user-pool-id "$POOL" --username "$user" 2>/dev/null
  done
}
trap cleanup EXIT

login() {   # create a confirmed user without sending an email, and print its ID token
  aws cognito-idp admin-create-user --user-pool-id "$POOL" --username "$1" \
    --user-attributes Name=email,Value="$1" Name=email_verified,Value=true \
    --message-action SUPPRESS >/dev/null
  aws cognito-idp admin-set-user-password --user-pool-id "$POOL" --username "$1" \
    --password "$PASS" --permanent
  aws cognito-idp initiate-auth --client-id "$CLIENT" --auth-flow USER_PASSWORD_AUTH \
    --auth-parameters USERNAME="$1",PASSWORD="$PASS" \
    --query AuthenticationResult.IdToken --output text
}

fail() { echo "FAIL  $1"; FAILED=1; }

check() {   # check "title" expected-status METHOD path token [body]
  local args=(-s -w '\n%{http_code}' -X "$3" "$API$4" -H 'Content-Type: application/json')
  [ -n "$5" ] && args+=(-H "Authorization: $5")
  [ -n "$6" ] && args+=(-d "$6")
  local out status
  out=$(curl "${args[@]}"); status=${out##*$'\n'}; BODY=${out%$'\n'*}
  if [ "$status" = "$2" ]; then echo "PASS  $1 ($status)"
  else fail "$1: expected $2, got $status  $BODY"; fi
}

TOKEN_A=$(login "$USER_A"); TOKEN_B=$(login "$USER_B")

check "CORS check without a token"      200 OPTIONS /orders ""
check "No token is rejected"            401 GET    /orders ""
check "A creates an order"              201 POST   /orders "$TOKEN_A" \
  '{"customer_name":"דנה כהן","product_description":"עוגת שוקולד","price":149.9,"business_id":"other"}'
case "$BODY" in *'"business_id": "other"'*) fail "business_id was taken from the body";; esac
ID=$(echo "$BODY" | python3 -c 'import json,sys; print(json.load(sys.stdin)["order"]["order_id"])')
check "Missing fields are rejected"     400 POST   /orders "$TOKEN_A" '{"price":5}'
check "A reads the order"               200 GET    "/orders/$ID" "$TOKEN_A"
check "A updates the price"             200 PUT    "/orders/$ID" "$TOKEN_A" '{"price":120}'
check "B cannot read A's order"         404 GET    "/orders/$ID" "$TOKEN_B"
check "B cannot update A's order"       404 PUT    "/orders/$ID" "$TOKEN_B" '{"price":1}'
check "B cannot delete A's order"       404 DELETE "/orders/$ID" "$TOKEN_B"
sleep 2   # the index is updated a moment after the write
check "A lists orders"                  200 GET    /orders "$TOKEN_A"
case "$BODY" in *"$ID"*) ;; *) fail "the order is missing from A's list";; esac
check "B lists orders"                  200 GET    "/orders?business_id=other" "$TOKEN_B"
case "$BODY" in *"$ID"*) fail "B sees A's order";; esac
check "A deletes the order"             200 DELETE "/orders/$ID" "$TOKEN_A"
check "The deleted order is gone"       404 GET    "/orders/$ID" "$TOKEN_A"

if [ $FAILED = 0 ]; then echo "All checks passed"; else echo "Some checks failed"; exit 1; fi
