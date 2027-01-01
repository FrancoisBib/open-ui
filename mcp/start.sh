#!/bin/sh
# Run by the nginx entrypoint: keep the MCP server alive next to nginx.
(while :; do su -s /bin/sh nginx -c 'exec python3 -B /opt/mcp/server.py'; sleep 2; done) &
