## Waku Testing Automation

A small Python script that spins up two [nwaku](https://github.com/logos-messaging/logos-delivery) nodes in Docker and checks that they talk to each other over relay.

### What it tests
1. Node 1 starts and its REST API answers
2. Node 2 starts, bootstrapping discovery from Node 1's ENR
3. Both nodes subscribe to the content topic `/my-app/2/chatroom-1/proto`
4. Both nodes have at least one connected peer
5. A message published on Node 1 is received by Node 2 (polled for up to 20s)

Containers are always removed (also on Ctrl+C or SIGTERM), the `waku` Docker network is removed if the script created it, and the script exits non-zero if any check fails.

### Requirements
- Docker (daemon running)
- Python 3.9+

### How to run
```
git clone https://github.com/stavares843/waku.git
cd waku
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
python3 test_suite.py
```

The full log is also written to `waku_test.log`.

### Configuration
| Env var | Default | Purpose |
| --- | --- | --- |
| `NWAKU_IMAGE` | `wakuorg/nwaku:v0.24.0` | nwaku Docker image to test |

Example: `NWAKU_IMAGE=wakuorg/nwaku:v0.39.2 python3 test_suite.py`. Only v0.24.0 has been used with this script so far; newer tags may need flag or payload changes.

### Ports
| Node | REST | TCP | WebSocket | discv5 (UDP) |
| --- | --- | --- | --- | --- |
| Node 1 | 21161 | 21162 | 21163 | 21164 |
| Node 2 | 21171 | 21172 | 21173 | 21174 |

These host ports must be free.

### Output
The run ends with a summary like this one, from CI:
```
TEST SUMMARY
PASS - Start Node 1: http://127.0.0.1:21161
PASS - Start Node 2: http://127.0.0.1:21171
PASS - Subscribe to topic (http://127.0.0.1:21161): OK
PASS - Subscribe to topic (http://127.0.0.1:21171): OK
PASS - Peer connection: node1=1 peers, node2=1 peers
PASS - Publish message: OK
PASS - Cross-node delivery: received on http://127.0.0.1:21171
Total: 7  Passed: 7  Failed: 0
```

Demo: https://github.com/stavares843/waku/assets/29093946/79c513cc-1a72-471d-990e-b2659cc2f7c2

### Upstream
The `waku-org` GitHub org was renamed: `github.com/waku-org/nwaku` now redirects to [logos-messaging/logos-delivery](https://github.com/logos-messaging/logos-delivery). Docker images are still published as [`wakuorg/nwaku`](https://hub.docker.com/r/wakuorg/nwaku).

### License
MIT, see [LICENSE](LICENSE).
