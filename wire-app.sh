#!/usr/bin/env bash
set -euo pipefail
umask 077

demo_ip=${1:?Cần IPv4 riêng của EC2 demo.}
k() { sudo k3s kubectl -n napas "$@"; }
state_dir=${XDG_STATE_HOME:-$HOME/.local/state}/napas-seed
test -s "$state_dir/keys/BANK_A.pem" && test -s "$state_dir/keys/BANK_B.pem"
for bank in BANK_A BANK_B; do
    path=$state_dir/keys/$bank.switch
    [[ -s $path ]] || openssl rand -hex 32 > "$path"
done

k create configmap napas-bank-directory --dry-run=client -o yaml \
    --from-literal="NAPAS_SWITCHING_BANK_ENDPOINTS={\"BANK_A\":\"http://$demo_ip:38101/bank-a\",\"BANK_B\":\"http://$demo_ip:38101/bank-b\"}" |
    k apply -f -
python3 - "$state_dir/keys" <<'PY' | k patch secret switching-secrets --type merge --patch-file /dev/stdin
import json
import sys
from pathlib import Path

directory = Path(sys.argv[1])
keys = {code: (directory / f"{code}.switch").read_text().strip() for code in ("BANK_A", "BANK_B")}
print(json.dumps({"stringData": {"NAPAS_SWITCHING_BANK_KEYS": json.dumps(keys)}}))
PY
k set env deployment/settlement NAPAS_SETTLEMENT_NHNN_DEMO_ENABLED=true
cat <<'YAML' | k apply -f -
apiVersion: v1
kind: Service
metadata:
  name: settlement-nhnn-demo
  namespace: napas
spec:
  selector: {app: settlement}
  type: NodePort
  ports: [{name: http, port: 8003, targetPort: 8003, nodePort: 30803}]
YAML
k rollout restart deployment/switching deployment/switching-worker
for deployment in switching switching-worker settlement; do
    k rollout status "deployment/$deployment" --timeout=150s
done
