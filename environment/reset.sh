#!/bin/sh
set -eu
clean=/opt/services/clean_state
config=/opt/services/supervisord.conf
running=false
if [ -S /run/health-camp-supervisor.sock ]; then
    supervisorctl -c "$config" stop portal8081 portal8082 portal8083
    running=true
fi
mkdir -p /workspace /var/lib/health-camp
find /workspace -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
cp -a "$clean/workspace/." /workspace/
chown -R agent:agent /workspace
install -d -o agent -g service -m 0775 /workspace/output
rm -f /var/lib/health-camp/health_camp.db-wal /var/lib/health-camp/health_camp.db-shm
install -o healthcamp -g service -m 0660 "$clean/db/health_camp.db" /var/lib/health-camp/health_camp.db
chown healthcamp:service /var/lib/health-camp
chmod 0770 /var/lib/health-camp
if [ "$running" = true ]; then
    supervisorctl -c "$config" start portal8081 portal8082 portal8083
fi
