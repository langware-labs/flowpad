"""A REST call sent over the socket is judged as its caller: the one who opened the socket."""
import uuid

from starlette.testclient import TestClient

SEND = {"action": "credentials", "sub_path": "sealed/send", "method": "POST", "target_typeid": {"type": "compute_node", "id": "@local"}}


def test_a_machine_caller_is_not_a_person_over_the_socket_either(app, local_gate):
    local_gate.parent.mkdir(parents=True)
    local_gate.write_text("t" * 43, encoding="utf-8")
    machine = {"x-cookie-gate": "t" * 43, "host": "localhost:9007"}  # the CLI or a worker: the token as a header
    body = {"conversation_id": str(uuid.uuid4()), "name": "PT", "value": "canary", "recipients": ["u1"]}
    client = TestClient(app, base_url="http://localhost:9007")
    assert client.get("/api/v1/graph/bootstrap").status_code == 403, "the gate is on"
    assert client.get("/api/v1/graph/bootstrap", headers=machine).status_code == 200  # makes the @local node
    over_http = client.post("/api/v1/graph/compute_node/@local/credentials/sealed/send", json=body, headers=machine)
    assert "human_only" in over_http.text, "over HTTP this caller is refused as not a person"
    with client.websocket_connect(f"/api/v1/connect/ws/{uuid.uuid4()}", headers=machine) as ws:
        ws.receive_json()
        ws.send_json({"message_type": "rest_api_msg", "message_id": "m1", "body": body, **SEND})
        while (reply := ws.receive_json()).get("response_message_id") != "m1":
            pass
    assert "human_only" in str(reply), "the same caller got past the person-only check by asking over the socket"
