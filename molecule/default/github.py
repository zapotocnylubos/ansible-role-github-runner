#!/usr/bin/env python3
"""A stand-in for GitHub: what the runner controller and its listener ask of it, and nothing else.

It takes a GitHub App's token only when it is signed with the App's key and the App is let in. The tests steer it at
/test/...: let an App in, queue a job, finish it, and read what happened.
"""
import base64
import http.server
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid

BASE = sys.argv[1]
KEYS = {"1111": "/etc/app-1.pub.pem", "3333": "/etc/app-2.pub.pem"}
GROUPS = {"default": 1, "ci": 2}
lock = threading.Lock()
state = {
    "app": "1111",      # the App let in
    "seen": [],         # the Apps that signed in, last one last
    "scale_sets": {},   # id: {id, name, runnerGroupId}
    "assigned": 0,      # jobs GitHub gave to the runners
    "finished": False,  # whether the job is done
    "runners": {},      # id: name
    "completed": [],    # the runners whose job ran to its end
    "outbox": [],       # messages for the listener
    "capacity": None,   # the most jobs the listener said it takes
}
counter = iter(range(1, 1 << 30))


def part(data):
    return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()


def unpart(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def app_of(authorization):
    """The App that signed this token, if its signature is right."""
    header, payload, signature = authorization.removeprefix("Bearer ").split(".")
    app = str(json.loads(unpart(payload))["iss"])
    with tempfile.NamedTemporaryFile() as file:
        file.write(unpart(signature))
        file.flush()
        check = subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", KEYS.get(app, "/dev/null"), "-signature", file.name],
            input=f"{header}.{payload}".encode(), capture_output=True, check=False)
    return app if check.returncode == 0 else None


def statistics():
    n = state["assigned"]
    return {"totalAvailableJobs": 0, "totalAcquiredJobs": n, "totalAssignedJobs": n, "totalRunningJobs": n,
            "totalRegisteredRunners": len(state["runners"]), "totalBusyRunners": n, "totalIdleRunners": 0}


def message(*jobs):
    state["outbox"].append({"messageId": next(counter), "messageType": "RunnerScaleSetJobMessages",
                            "body": json.dumps(jobs), "statistics": statistics()})


def session(scale_set):
    return {"sessionId": str(uuid.uuid4()), "ownerName": "test", "runnerScaleSet": state["scale_sets"].get(scale_set),
            "messageQueueUrl": f"{BASE}/messages", "messageQueueAccessToken": "test", "statistics": statistics()}


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def reply(self, status, data=None):
        body = b"" if data is None else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_any(self):
        url = urllib.parse.urlparse(self.path)
        path, query = re.sub("/+", "/", url.path).rstrip("/"), dict(urllib.parse.parse_qsl(url.query))
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        data = json.loads(raw) if raw.strip() else {}
        if path == "/messages" and self.command == "GET":
            return self.next_message()
        with lock:
            return self.answer(self.command, path, query, data)

    do_GET = do_POST = do_PATCH = do_DELETE = handle_any

    def next_message(self):
        """Holds the request for a while when there is nothing to say, as GitHub does."""
        state["capacity"] = int(self.headers.get("X-ScaleSetMaxCapacity") or 0)
        for _ in range(10):
            with lock:
                if state["outbox"]:
                    return self.reply(200, state["outbox"][0])
            time.sleep(0.5)
        return self.reply(202)

    def answer(self, method, path, query, data):
        if path.startswith("/test/"):
            return self.steer(path, query)
        if re.fullmatch(r"/api/v3/app/installations/2222/access_tokens", path):
            app = app_of(self.headers["Authorization"])
            if app is None or app != state["app"]:
                return self.reply(401, {"message": "Bad credentials"})
            state["seen"].append(app)
            return self.reply(201, {"token": "installation", "expires_at": "2099-01-01T00:00:00Z"})
        if path == "/api/v3/orgs/acme/actions/runners/registration-token":
            return self.reply(201, {"token": "registration", "expires_at": "2099-01-01T00:00:00Z"})
        if path == "/api/v3/actions/runner-registration":
            token = f"{part({'alg': 'HS256', 'typ': 'JWT'})}.{part({'exp': int(time.time()) + 3600})}.c2ln"
            return self.reply(200, {"url": BASE, "token": token})
        if path == "/_apis/runtime/runnergroups":
            name = query["groupName"]
            found = [{"id": GROUPS[name], "name": name}] if name in GROUPS else []
            return self.reply(200, {"count": len(found), "value": found})
        if path.startswith("/_apis/runtime/runnerscalesets"):
            return self.scale_set(method, path.split("/")[4:], query, data)
        if path.startswith("/_apis/distributedtask/pools/0/agents"):
            return self.agent(method, path.split("/")[6:], query)
        if path.startswith("/messages/") and method == "DELETE":
            state["outbox"] = [m for m in state["outbox"] if str(m["messageId"]) != path.split("/")[2]]
            return self.reply(204)
        return self.reply(404, {"message": path})

    def scale_set(self, method, rest, query, data):
        sets = state["scale_sets"]
        if not rest and method == "GET":
            found = [s for s in sets.values() if s["name"] == query.get("name")]
            return self.reply(200, {"count": len(found), "value": found})
        if not rest:
            new = {**data, "id": next(counter), "runnerGroupName": "ci"}
            sets[new["id"]] = new
            return self.reply(200, new)
        number = int(rest[0])
        if rest[1:] == ["generatejitconfig"]:
            runner = {"id": next(counter), "name": data["name"], "runnerScaleSetId": number}
            state["runners"][runner["id"]] = data["name"]
            if state["assigned"]:
                message({"messageType": "JobStarted", "runnerId": runner["id"], "runnerName": data["name"],
                         "runnerRequestId": 1, "ownerName": "acme", "repositoryName": "shop", "jobId": "job-1",
                         "workflowRunId": 1, "jobDisplayName": "test"})
            return self.reply(200, {"runner": runner, "encodedJITConfig": "dGVzdA=="})
        if rest[1:2] == ["sessions"]:
            return self.reply(204) if method == "DELETE" else self.reply(200, session(number))
        if number not in sets:
            return self.reply(404, {"typeName": "NotFoundException", "message": "no such scale set"})
        if method == "DELETE":
            del sets[number]
            return self.reply(204)
        sets[number].update(data)
        return self.reply(200, sets[number])

    def agent(self, method, rest, query):
        runners = state["runners"]
        if not rest:
            found = [{"id": i, "name": n} for i, n in runners.items() if n == query.get("agentName")]
            return self.reply(200, {"count": len(found), "value": found})
        number = int(rest[0])
        if number not in runners:
            return self.reply(404, {"typeName": "AgentNotFoundException", "message": "no such runner"})
        if method == "DELETE":
            if state["assigned"]:
                return self.reply(400, {"typeName": "JobStillRunningException", "message": "still running"})
            del runners[number]
            return self.reply(204)
        return self.reply(200, {"id": number, "name": runners[number]})

    def steer(self, path, query):
        if path == "/test/let-in":
            state["app"] = query["app"]
        elif path == "/test/queue":
            state.update(assigned=1, finished=False, completed=[])
            message()
        elif path == "/test/finish":
            state.update(assigned=0, finished=True)
            message()
        elif path == "/test/idle":
            state["finished"] = False
        elif path == "/test/work":  # what the job itself asks: may I end?
            if not state["finished"]:
                return self.reply(425)
            state["completed"].append(query["runner"])
        return self.reply(200, {**state, "scale_sets": list(state["scale_sets"].values())})

    def log_message(self, *args):
        print(self.command, self.path, args[1], flush=True)


http.server.ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
