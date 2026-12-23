from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .diary import DiaryError, NoteNotFound, RevisionConflict
from .graph import ClaimConflict, ClaimNotFound, GraphUnavailable
from .recall import RecallUnavailable, insufficient_answer
from .relationships import RELATIONSHIPS


STATIC = Path(__file__).with_name("static")
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/claim-inspector.js": ("claim-inspector.js", "text/javascript; charset=utf-8"),
    "/clarifications.js": ("clarifications.js", "text/javascript; charset=utf-8"),
}


class DiaryServer(ThreadingHTTPServer):
    def __init__(self, diary, host, port, *, answer_agent=None, graph=None):
        self.diary = diary
        self.answer_agent = answer_agent
        self.graph = graph
        super().__init__((host, port), DiaryHandler)


class DiaryHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        asset = ASSETS.get(urlsplit(self.path).path)
        if asset:
            name, content_type = asset
            self.send_content(HTTPStatus.OK, (STATIC / name).read_bytes(), content_type)
            return
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_PUT(self):
        self.dispatch("PUT")

    def dispatch(self, method):
        path = urlsplit(self.path).path
        try:
            status, data = self.route(method, path)
        except NoteNotFound as error:
            status, data = HTTPStatus.NOT_FOUND, {"error": str(error)}
        except RevisionConflict as error:
            status, data = HTTPStatus.CONFLICT, {"error": str(error)}
        except DiaryError as error:
            status, data = HTTPStatus.BAD_REQUEST, {"error": str(error)}
        except GraphUnavailable as error:
            status, data = HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(error)}
        self.send_json(status, data)

    def route(self, method, path):
        diary = self.server.diary
        if path == "/api/notes":
            if method == "GET":
                return HTTPStatus.OK, diary.list_notes()
            if method == "POST":
                body = self.read_json()
                return HTTPStatus.CREATED, diary.create_note(body.get("title"), body.get("folder", "Diary"))
        if path == "/api/search" and method == "GET":
            query = parse_qs(urlsplit(self.path).query).get("q", [""])[0]
            return HTTPStatus.OK, diary.search(query)
        if path == "/api/claim-entities" and method == "GET":
            if self.server.graph is None:
                return HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Configure the memory graph to search entities."}
            query = parse_qs(urlsplit(self.path).query).get("q", [""])[0]
            return HTTPStatus.OK, self.server.graph.find_entities(query, limit=8)
        parts = path.split("/")
        if parts[:3] == ["", "api", "claims"]:
            if len(parts) == 4 and method == "GET":
                return self.claim_resource(unquote(parts[3]))
            if len(parts) == 5 and parts[4] == "corrections" and method == "POST":
                return self.claim_resource(unquote(parts[3]), self.read_json())
        if parts[:3] == ["", "api", "notes"] and len(parts) == 4 and method == "GET":
            return HTTPStatus.OK, diary.get_note(parts[3])
        if (parts[:3] == ["", "api", "notes"] and len(parts) == 7
                and parts[4] == "clarifications" and parts[6] == "reply"):
            if method == "GET":
                return HTTPStatus.OK, diary.get_clarification_reply(parts[3], parts[5])
            if method == "POST":
                body = self.read_json()
                return HTTPStatus.OK, diary.reply_to_clarification(
                    parts[3], parts[5], candidate_id=body.get("candidate_id"), text=body.get("text"),
                )
        if parts[:3] == ["", "api", "notes"] and len(parts) == 5:
            note_id, resource = parts[3:]
            if resource == "clarifications" and method == "GET":
                return HTTPStatus.OK, diary.list_clarifications(note_id)
            if resource == "draft" and method == "PUT":
                body = self.read_json()
                return HTTPStatus.OK, diary.save_draft(note_id, body.get("html"), revision=body.get("revision"))
            if resource == "paragraphs" and method == "POST":
                body = self.read_json()
                return HTTPStatus.CREATED, diary.append_paragraph(
                    note_id, body.get("html"), paragraph_id=body.get("id"), revision=body.get("revision"),
                )
            if resource == "answers" and method == "POST":
                body = self.read_json()
                return HTTPStatus.CREATED, self.ask_memory(note_id, body)
        return HTTPStatus.NOT_FOUND, {"error": "Page not found."}

    def claim_resource(self, claim_id, correction=None):
        graph = self.server.graph
        if graph is None:
            return HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Configure the memory graph to inspect claims."}
        try:
            if correction is None:
                claim = graph.get_claim(claim_id)
                if claim is None:
                    raise ClaimNotFound("Claim not found.")
                status = HTTPStatus.OK
            else:
                claim = graph.correct_claim(claim_id, correction.get("id"), correction.get("changes"))
                status = HTTPStatus.CREATED
        except ClaimNotFound as error:
            return HTTPStatus.NOT_FOUND, {"error": str(error)}
        except ClaimConflict as error:
            return HTTPStatus.CONFLICT, {"error": str(error)}
        except ValueError as error:
            return HTTPStatus.BAD_REQUEST, {"error": str(error)}
        evidence = [resolved for source in claim["evidence"] if (resolved := self.resolve_evidence(source)) is not None]
        return status, {**claim, "evidence": evidence, "relationship_types": RELATIONSHIPS}

    def resolve_evidence(self, source):
        passage = self.server.diary.get_passage(
            source.get("note_id"), source.get("paragraph_id"), reply_id=source.get("reply_id"),
        )
        if passage is None:
            return None
        text = passage["text"]
        if "start" in source or "end" in source:
            start, end = source.get("start"), source.get("end")
            if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
                    or text[start:end] != source.get("text")):
                return None
        else:
            start, end = 0, len(text)
            if source.get("text", text) != text:
                return None
        return {**source, "title": passage["title"], "created_at": passage["created_at"],
                "text": text[start:end], "start": start, "end": end}

    def ask_memory(self, note_id, body):
        diary = self.server.diary
        exchange = diary.begin_answer(note_id, body.get("question"), answer_id=body.get("id"))
        if exchange["status"] == "complete":
            return exchange
        agent = self.server.answer_agent
        try:
            if agent is None:
                raise RecallUnavailable("Configure the memory graph to ask a question.")
            result = agent.answer(exchange["question"])
            citations = []
            for citation in result["citations"]:
                resolved = self.resolve_evidence(citation)
                if resolved is None:
                    result = insufficient_answer()
                    citations = []
                    break
                citations.append(resolved)
            response = {**result, "citations": citations, "status": "complete"}
        except RecallUnavailable as error:
            response = {"status": "error", "error": str(error)}
        return diary.finish_answer(exchange["id"], response)

    def log_request(self, code="-", size="-"):
        self.log_message('"%s %s" %s %s', self.command, urlsplit(self.path).path, str(code), str(size))

    def read_json(self):
        if self.headers.get_content_type() != "application/json":
            raise DiaryError("Send an application/json request.")
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 1024 * 1024:
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, UnicodeError) as error:
            raise DiaryError("Send a JSON object up to 1 MiB.") from error
        return body

    def send_json(self, status, data):
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_content(status, payload, "application/json; charset=utf-8")

    def send_content(self, status, payload, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; base-uri 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(payload)


def create_server(diary, host="127.0.0.1", port=8000, *, answer_agent=None, graph=None):
    return DiaryServer(diary, host, port, answer_agent=answer_agent, graph=graph)
