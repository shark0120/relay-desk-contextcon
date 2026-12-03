# Run as relaydb inside the project WSL distribution.
set -eu
base=/var/lib/relay-yb
bin=/opt/relay-yb218/bin
cd "$base"
exec 9>"$base/start.lock"
flock 9
if ! pgrep -u relaydb -x yb-master >/dev/null; then
  nohup "$bin/yb-master" --fs_data_dirs="$base/master" --rpc_bind_addresses=127.0.0.1:17100 \
    --master_addresses=127.0.0.1:17100 --webserver_interface=127.0.0.1 --webserver_port=17000 \
    --replication_factor=1 --num_cpus=2 --memory_limit_hard_bytes=805306368 --callhome_enabled=false \
    >"$base/master.out" 2>&1 </dev/null 9>&- &
fi
if ! pgrep -u relaydb -x yb-tserver >/dev/null; then
  nohup "$bin/yb-tserver" --fs_data_dirs="$base/tserver" --rpc_bind_addresses=127.0.0.1:19100 \
    --tserver_master_addrs=127.0.0.1:17100 --webserver_interface=127.0.0.1 --webserver_port=19000 \
    --pgsql_proxy_bind_address=127.0.0.1:15433 --cql_proxy_bind_address=127.0.0.1:19042 \
    --redis_proxy_bind_address=127.0.0.1:16379 --num_cpus=2 --memory_limit_hard_bytes=1073741824 \
    --callhome_enabled=false >"$base/tserver.out" 2>&1 </dev/null 9>&- &
fi
for i in $(seq 1 90); do
  if PGCONNECT_TIMEOUT=2 "$bin/ysqlsh" -h 127.0.0.1 -p 15433 -U yugabyte -d yugabyte -Atqc 'SELECT 1' 2>/dev/null | grep -qx 1; then exit 0; fi
  sleep 1
done
echo 'YSQL startup timed out. Inspect the logs in /var/lib/relay-yb.' >&2
exit 1

