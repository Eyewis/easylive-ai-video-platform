"""在本机为 EasyLive Java 提供视频搜索 Agent。"""

import json
import logging
import os
import time
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener

from video_search_agent import DEFAULT_MODEL, deepseek_completion, run_agent


SEARCH_TOKEN_HEADER = "X-EasyLive-Search-Token"
MAX_QUESTION_LENGTH = 240
REQUEST_TIMEOUT = 26
CATALOG_OPENER = build_opener(ProxyHandler({}))
LOGGER = logging.getLogger(__name__)


def remaining_time(deadline: float, limit: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RuntimeError("AI 找视频请求超时。")
    return min(remaining, limit)


def search_catalog(keyword: str, *, token: str, timeout: float) -> list[dict]:
    web_url = os.getenv("EASYLIVE_WEB_URL", "http://127.0.0.1:7071").rstrip("/")
    request = Request(
        f"{web_url}/video/aiSearchCandidates",
        data=urlencode({"keyword": keyword}).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    request.add_unredirected_header(SEARCH_TOKEN_HEADER, token)
    try:
        with CATALOG_OPENER.open(request, timeout=timeout) as response:
            result = json.loads(response.read(131072))
    except HTTPError as error:
        error.close()
        raise RuntimeError(f"EasyLive 视频检索返回 HTTP {error.code}。") from None
    except (OSError, HTTPException, ValueError):
        raise RuntimeError("EasyLive 视频检索请求失败。") from None
    if not isinstance(result, dict) or result.get("code") != 200 or not isinstance(result.get("data"), list):
        raise RuntimeError("EasyLive 未返回可用的视频候选结果。")

    videos = []
    for item in result["data"]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not isinstance(item.get("title"), str):
            raise RuntimeError("EasyLive 视频候选数据格式无效。")
        description = item.get("description")
        tags = item.get("tags")
        duration = item.get("durationSeconds")
        videos.append({
            "id": item["id"],
            "title": item["title"],
            "description": description[:600] if isinstance(description, str) else "",
            "tags": tags[:256] if isinstance(tags, str) else "",
            "durationSeconds": duration if type(duration) is int and duration > 0 else None,
        })
    return videos


def recommend(question: str, token: str, *, api_key: str, model: str) -> list[dict]:
    deadline = time.monotonic() + REQUEST_TIMEOUT

    def complete(messages, tool_choice):
        return deepseek_completion(messages, tool_choice, api_key=api_key, model=model,
                                   timeout=remaining_time(deadline, 13))

    def search(keyword):
        return search_catalog(keyword, token=token, timeout=remaining_time(deadline, 4))

    return run_agent(question, complete, search)


class VideoSearchHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/search":
            self.respond(404, {"error": "接口不存在。"})
            return

        token = self.headers.get(SEARCH_TOKEN_HEADER, "")
        if not token:
            self.respond(403, {"error": "缺少候选检索凭据。"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError
            payload = json.loads(self.rfile.read(length))
            question = payload.get("question") if isinstance(payload, dict) else None
            if not isinstance(question, str) or not 0 < len(question.strip()) <= MAX_QUESTION_LENGTH:
                raise ValueError
        except ValueError:
            self.respond(400, {"error": "请输入 1 至 240 字的视频搜索需求。"})
            return

        api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
        if not api_key:
            LOGGER.warning("缺少 DEEPSEEK_API_KEY 环境变量。")
            self.respond(503, {"error": "DeepSeek 服务尚未配置。"})
            return

        model = os.getenv("DEEPSEEK_MODEL", "").strip() or DEFAULT_MODEL
        try:
            recommendations = recommend(question.strip(), token, api_key=api_key, model=model)
        except RuntimeError as error:
            LOGGER.warning("AI 找视频失败。%s", error)
            self.respond(503, {"error": "AI 找视频暂时不可用。"})
            return
        self.respond(200, {"recommendations": recommendations})

    def respond(self, status: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    logging.basicConfig(level=logging.INFO)
    port = int(os.getenv("EASYLIVE_AGENT_PORT", "8091"))
    with ThreadingHTTPServer(("127.0.0.1", port), VideoSearchHandler) as server:
        LOGGER.info("EasyLive 视频搜索 Agent 正在监听 127.0.0.1:%s", server.server_port)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
