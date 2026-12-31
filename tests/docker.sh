#!/bin/sh
# A note must survive replacing the container. Needs an image named "brain".
set -eu
key="test-only-setup-key-0123456789"
url="http://127.0.0.1:4799"

start() {
    docker run -d --name brain-test -p 4799:8080 -e PORT=8080 -e BRAIN_SETUP_KEY="$key" \
        -v brain-test-data:/data brain >/dev/null
    for _ in $(seq 30); do
        curl -fs "$url/health" >/dev/null && return
        sleep 1
    done
    docker logs brain-test
    exit 1
}
clean() {
    docker rm -f brain-test >/dev/null 2>&1 || true
    docker volume rm brain-test-data >/dev/null 2>&1 || true
}
trap clean EXIT
clean

start
token=$(curl -fs "$url/v1/projects" -H "Authorization: Bearer $key" \
    -H "Content-Type: application/json" -d '{"name":"p","owner":"o","device":"d"}' |
    sed 's/.*"token":"\([^"]*\)".*/\1/')
now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
curl -fs "$url/v1/entries" -H "Authorization: Bearer $token" \
    -H "Content-Type: application/json" -o /dev/null \
    -d "{\"id\":\"p_0123456789\",\"kind\":\"progress\",\"body\":{\"done\":\"kept\",\"next\":\"n\"},
        \"agent\":\"a\",\"session_id\":\"s\",\"created_at\":\"$now\",\"sent_at\":\"$now\"}"

user=$(docker exec brain-test stat -c %U /proc/1)
test "$user" = brain || { echo "the server runs as $user"; exit 1; }

docker rm -f brain-test >/dev/null
start
curl -fs "$url/v1/entries/p_0123456789" -H "Authorization: Bearer $token" | grep -q '"kept"'
echo "The note survived, and the server runs as brain."
