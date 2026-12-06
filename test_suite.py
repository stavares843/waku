import base64
import logging
import os
import signal
import subprocess
import sys
import time
from urllib.parse import quote

try:
    import requests
except ImportError:
    print("Error: 'requests' is not installed. Run: pip install -r requirements.txt")
    sys.exit(1)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler('waku_test.log')
    ]
)
logger = logging.getLogger(__name__)

NWAKU_IMAGE = os.environ.get("NWAKU_IMAGE", "wakuorg/nwaku:v0.24.0")
NETWORK_NAME = "waku"


class WakuNodeManager:
    def __init__(self):
        self.base_url_node1 = "http://127.0.0.1:21161"
        self.base_url_node2 = "http://127.0.0.1:21171"
        self.container_name_node1 = "waku_node1"
        self.container_name_node2 = "waku_node2"
        self.test_results = []
        self.created_network = False

    def node_args(self):
        return [
            "--listen-address=0.0.0.0",
            "--rest=true",
            "--rest-admin=true",
            "--websocket-support=true",
            "--log-level=TRACE",
            "--rest-relay-cache-capacity=100",
            "--websocket-port=21163",
            "--rest-port=21161",
            "--tcp-port=21162",
            "--discv5-udp-port=21164",
            "--rest-address=0.0.0.0",
            "--peer-exchange=true",
            "--discv5-discovery=true",
            "--relay=true",
        ]

    def start_node(self, name, host_port_base, extra_args=None):
        logger.info(f"Starting {name}...")
        ports = []
        for offset in range(3):  # rest, tcp, websocket
            ports += ["-p", f"{host_port_base + offset}:{21161 + offset}"]
        ports += ["-p", f"{host_port_base + 3}:21164/udp"]  # discv5 is UDP
        try:
            result = subprocess.run(
                ["docker", "run", "-d", "--rm", "--name", name, "--network", NETWORK_NAME]
                + ports + [NWAKU_IMAGE] + self.node_args() + (extra_args or []),
                check=True, capture_output=True, text=True
            )
            logger.info(f"{name} started. Container ID: {result.stdout.strip()}")
            return True
        except subprocess.CalledProcessError as e:
            logger.error(f"Failed to start {name}: {e.stderr}")
            return False

    def start_waku_node1(self):
        return self.start_node(self.container_name_node1, 21161)

    def start_waku_node2(self):
        enr_uri = self.get_enr_uri(self.base_url_node1)
        if not enr_uri:
            logger.error("Cannot start Node 2 without Node 1's ENR URI")
            return False
        # Node 1 listens on 0.0.0.0, so its ENR advertises no usable IP.
        # Dial it directly as a static peer using its address on the Docker network.
        node1_addr = self.get_node1_multiaddr()
        if not node1_addr:
            logger.error("Cannot start Node 2 without Node 1's address")
            return False
        return self.start_node(self.container_name_node2, 21171,
                               [f"--discv5-bootstrap-node={enr_uri}",
                                f"--staticnode={node1_addr}"])

    def get_node1_multiaddr(self):
        ip = subprocess.run(
            ["docker", "inspect", "-f",
             "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
             self.container_name_node1],
            capture_output=True, text=True).stdout.strip()
        try:
            info = requests.get(f"{self.base_url_node1}/debug/v1/info", timeout=10).json()
        except (requests.exceptions.RequestException, ValueError) as e:
            logger.error(f"Failed to read Node 1 info: {e}")
            return None
        peer_ids = [a.split("/p2p/")[-1] for a in info.get("listenAddresses", []) if "/p2p/" in a]
        if not ip or not peer_ids:
            logger.error(f"Node 1 address incomplete: ip={ip!r}, peer ids={peer_ids}")
            return None
        addr = f"/ip4/{ip}/tcp/21162/p2p/{peer_ids[0]}"
        logger.info(f"Node 1 address: {addr}")
        return addr

    def stop_waku_node(self, container_name):
        # rm -f also removes containers that were created but failed to start
        # (e.g. host port in use), which --rm and docker stop leave behind.
        logger.info(f"Removing container {container_name}...")
        result = subprocess.run(["docker", "rm", "-f", container_name],
                                capture_output=True, text=True)
        if result.returncode == 0:
            logger.info(f"Container {container_name} removed")
        elif "No such container" not in result.stderr:
            logger.error(f"Error stopping container {container_name}: {result.stderr}")

    def create_docker_network(self):
        logger.info("Creating Docker network...")
        check_network_cmd = subprocess.run(
            ["docker", "network", "inspect", NETWORK_NAME],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE
        )
        if check_network_cmd.returncode != 0:
            try:
                # Try with the original subnet first
                result = subprocess.run([
                    "docker", "network", "create", "--driver", "bridge",
                    "--subnet", "172.18.0.0/16", "--gateway", "172.18.0.1", NETWORK_NAME
                ], capture_output=True, text=True)

                if result.returncode != 0 and "overlaps" in result.stderr:
                    # If subnet overlaps, create without explicit subnet and let Docker choose
                    logger.warning("Subnet overlap detected, creating network with auto-assigned subnet...")
                    subprocess.run([
                        "docker", "network", "create", NETWORK_NAME
                    ], check=True, capture_output=True, text=True)
                elif result.returncode != 0:
                    raise subprocess.CalledProcessError(result.returncode, result.args, result.stdout, result.stderr)

                self.created_network = True
                logger.info("Docker network created successfully")
                return True
            except subprocess.CalledProcessError as e:
                logger.error(f"Failed to create Docker network: {e.stderr}")
                return False
        else:
            logger.info("Docker network already exists")
            return True

    def delete_docker_network(self):
        if not self.created_network:
            return  # never delete a network this run did not create
        logger.info("Deleting Docker network...")
        # --rm removal happens just after stop, so retry briefly if endpoints remain
        for attempt in range(3):
            result = subprocess.run(["docker", "network", "rm", NETWORK_NAME],
                                    capture_output=True, text=True)
            if result.returncode == 0:
                logger.info("Docker network deleted successfully")
                return
            if "not found" in result.stderr:
                return
            time.sleep(2)
        logger.error(f"Error deleting Docker network: {result.stderr}")

    def subscribe_to_topic(self, topic, base_url):
        logger.info(f"Subscribing to topic {topic} on {base_url}...")
        headers = {
            "content-type": "application/json",
            "accept": "text/plain"
        }
        try:
            response = requests.post(
                f"{base_url}/relay/v1/auto/subscriptions",
                headers=headers,
                json=[topic],
                timeout=10
            )
            response.raise_for_status()
            logger.info(f"Subscribed. Response: {response.text}")
            self.test_results.append((f"Subscribe to topic ({base_url})", True, response.text))
            return True
        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to subscribe to topic: {e}")
            self.test_results.append((f"Subscribe to topic ({base_url})", False, str(e)))
            return False

    def publish_message(self, payload, topic, base_url):
        logger.info(f"Publishing message to topic {topic} on {base_url}...")
        message_data = {
            "payload": base64.b64encode(payload.encode()).decode(),
            "contentTopic": topic,
            "timestamp": 0
        }
        try:
            response = requests.post(
                f"{base_url}/relay/v1/auto/messages",
                headers={"content-type": "application/json"},
                json=message_data,
                timeout=10
            )
            response.raise_for_status()
            logger.info(f"Message published. Response: {response.text}")
            self.test_results.append(("Publish message", True, response.text))
            return True
        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to publish message: {e}")
            self.test_results.append(("Publish message", False, str(e)))
            return False

    def confirm_message_received(self, payload, topic, base_url, max_wait=20):
        """Poll base_url until a message with this payload shows up on the topic."""
        logger.info(f"Waiting for message on topic {topic} at {base_url}...")
        encoded_topic = quote(topic, safe='')
        expected = base64.b64encode(payload.encode()).decode()
        deadline = time.time() + max_wait
        error = None
        while time.time() < deadline:
            try:
                response = requests.get(
                    f"{base_url}/relay/v1/auto/messages/{encoded_topic}",
                    timeout=10
                )
                response.raise_for_status()
                messages = response.json()
                if isinstance(messages, list) and any(m.get("payload") == expected for m in messages):
                    logger.info(f"Message received on {base_url}")
                    self.test_results.append(("Cross-node delivery", True, f"received on {base_url}"))
                    return True
                error = None
            except (requests.exceptions.RequestException, ValueError) as e:
                error = e
            time.sleep(2)
        details = f"no matching message within {max_wait}s" + (f" ({error})" if error else "")
        logger.error(f"Message not received on {base_url}: {details}")
        self.test_results.append(("Cross-node delivery", False, details))
        return False

    def get_peers_info(self, base_url):
        logger.info(f"Fetching peers information from {base_url}...")
        try:
            response = requests.get(f"{base_url}/admin/v1/peers", timeout=10)
            response.raise_for_status()
            peers = response.json()
            if not isinstance(peers, list):
                peers = []
            # The peer store also lists known but disconnected peers (e.g. the static node)
            peers = [p for p in peers
                     if any(proto.get("connected") for proto in p.get("protocols", []))]
            logger.info(f"Found {len(peers)} connected peers: {response.text}")
            return True, peers
        except (requests.exceptions.RequestException, ValueError, AttributeError) as e:
            logger.error(f"Failed to get peers info: {e}")
            return False, []

    def get_enr_uri(self, base_url, max_retries=5):
        logger.info(f"Fetching ENR URI from {base_url}...")
        for attempt in range(1, max_retries + 1):
            try:
                response = requests.get(f"{base_url}/debug/v1/info", timeout=10)
                response.raise_for_status()
                enr_uri = response.json().get("enrUri")
                if enr_uri:
                    logger.info(f"ENR URI retrieved: {enr_uri}")
                    return enr_uri
                logger.warning(f"Attempt {attempt}/{max_retries}: enrUri missing from response")
            except (requests.exceptions.RequestException, ValueError) as e:
                logger.warning(f"Attempt {attempt}/{max_retries} failed: {e}")
            if attempt < max_retries:
                time.sleep(3)
        logger.error("Failed to retrieve ENR URI after all retries")
        return None

    def wait_for_node_ready(self, base_url, max_wait=30):
        """Wait for node to be ready by checking the info endpoint"""
        logger.info(f"Waiting for node at {base_url} to be ready...")
        start_time = time.time()
        while time.time() - start_time < max_wait:
            try:
                response = requests.get(f"{base_url}/debug/v1/info", timeout=5)
                if response.status_code == 200:
                    logger.info(f"Node at {base_url} is ready")
                    return True
            except requests.exceptions.RequestException:
                pass
            time.sleep(2)
        logger.error(f"Node at {base_url} failed to become ready within {max_wait} seconds")
        return False

    def print_test_summary(self):
        """Print a summary of all test results"""
        logger.info("=" * 60)
        logger.info("TEST SUMMARY")
        logger.info("=" * 60)
        passed = sum(1 for _, success, _ in self.test_results if success)
        failed = len(self.test_results) - passed

        for test_name, success, details in self.test_results:
            status = "PASS" if success else "FAIL"
            logger.info(f"{status} - {test_name}: {details}")

        logger.info("=" * 60)
        logger.info(f"Total: {len(self.test_results)}  Passed: {passed}  Failed: {failed}")
        logger.info("=" * 60)
        return passed, failed


def run_tests(manager, test_topic):
    if not manager.create_docker_network():
        manager.test_results.append(("Create Docker network", False, "see log"))
        return

    if not (manager.start_waku_node1() and manager.wait_for_node_ready(manager.base_url_node1)):
        manager.test_results.append(("Start Node 1", False, "see log"))
        return
    manager.test_results.append(("Start Node 1", True, manager.base_url_node1))

    if not (manager.start_waku_node2() and manager.wait_for_node_ready(manager.base_url_node2)):
        manager.test_results.append(("Start Node 2", False, "see log"))
        return
    manager.test_results.append(("Start Node 2", True, manager.base_url_node2))

    # Both nodes subscribe before anything is published
    if not (manager.subscribe_to_topic(test_topic, manager.base_url_node1)
            and manager.subscribe_to_topic(test_topic, manager.base_url_node2)):
        return

    # Give discovery and the relay mesh a moment to form
    time.sleep(10)

    success1, peers1 = manager.get_peers_info(manager.base_url_node1)
    success2, peers2 = manager.get_peers_info(manager.base_url_node2)
    connected = success1 and success2 and len(peers1) > 0 and len(peers2) > 0
    manager.test_results.append(
        ("Peer connection", connected, f"node1={len(peers1)} peers, node2={len(peers2)} peers"))

    payload = f"Test message from Node 1 at {time.time()}"
    if manager.publish_message(payload, test_topic, manager.base_url_node1):
        manager.confirm_message_received(payload, test_topic, manager.base_url_node2)


def main():
    manager = WakuNodeManager()
    test_topic = "/my-app/2/chatroom-1/proto"
    logger.info(f"Starting Waku Node Test Suite with image {NWAKU_IMAGE}")
    logger.info("=" * 60)

    # Treat SIGTERM (kill, CI cancel) like Ctrl+C so cleanup still runs
    signal.signal(signal.SIGTERM, signal.default_int_handler)

    try:
        run_tests(manager, test_topic)
    except KeyboardInterrupt:
        logger.warning("Test interrupted by user")
        manager.test_results.append(("Run", False, "interrupted"))
    except Exception as e:
        logger.error(f"Unexpected error: {e}", exc_info=True)
        manager.test_results.append(("Run", False, str(e)))
    finally:
        manager.stop_waku_node(manager.container_name_node2)
        manager.stop_waku_node(manager.container_name_node1)
        manager.delete_docker_network()

    _, failed = manager.print_test_summary()
    logger.info("Waku Node Test Suite completed")
    return 0 if failed == 0 and manager.test_results else 1


if __name__ == "__main__":
    sys.exit(main())
