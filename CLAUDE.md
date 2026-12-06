# CLAUDE.md

A Python script (`test_suite.py`) that starts two nwaku nodes in Docker and checks that they relay a message between them.

## Run the tests

Needs Docker running. CI (`.github/workflows/test.yml`, workflow `test`) uses Python 3.15 on ubuntu-latest:

```
pip install -r requirements.txt
python test_suite.py
```

The log goes to `waku_test.log`. CI uploads it as an artifact even when the run fails. The script exits non-zero if any check fails.

## Config

- `NWAKU_IMAGE` sets the image. Default is `wakuorg/nwaku:v0.24.0`, the only tag tested so far.
- Host ports 21161 to 21164 (node 1) and 21171 to 21174 (node 2) must be free.

## Rules

- Node 1 listens on 0.0.0.0, so its ENR has no usable IP. Node 2 must keep the `--staticnode` multiaddr for node 1 (its Docker network IP) next to `--discv5-bootstrap-node`, or the nodes do not peer.
- Containers must always be removed, also on Ctrl+C and SIGTERM. Only remove the `waku` Docker network if the script created it.
- `requests` is the only dependency.
