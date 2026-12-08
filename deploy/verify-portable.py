"""Check the deployed gateway and bundled assets without writing business data."""

import argparse
import ipaddress
import json
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


class DirectOnly(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def is_trusted_origin(parts):
    if parts.scheme == "https" or parts.hostname == "localhost":
        return True
    try:
        return ipaddress.ip_address(parts.hostname).is_loopback
    except ValueError:
        return False


def require(condition, hint):
    if not condition:
        raise ValueError(hint)


class Deployment:
    def __init__(self, origin, timeout):
        self.origin = origin.rstrip("/")
        self.timeout = timeout
        self.opener = build_opener(ProxyHandler({}), DirectOnly())
        self.failures = 0

    def request(self, path, limit=2_000_000, payload=None):
        headers = {"Cache-Control": "no-cache"}
        if payload is not None:
            headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode() if payload is not None else None
        request = Request(self.origin + path, data=data, headers=headers)
        with self.opener.open(request, timeout=self.timeout) as response:
            return response.headers, response.read(limit)

    def json(self, path, payload=None):
        headers, body = self.request(path, payload=payload)
        require(headers.get_content_type() == "application/json", "应返回 JSON；可能命中了前端路由而非后端 API")
        info = json.loads(body)
        require(isinstance(info, dict) and info.get("success") is not False, "后端返回失败")
        return info

    def isolation(self, path, mime):
        headers, _ = self.request(path, limit=32)
        require(headers.get_content_type() == mime, f"应返回 {mime}")
        require(headers.get("Cross-Origin-Opener-Policy") == "same-origin", "缺少 COOP: same-origin")
        require(headers.get("Cross-Origin-Embedder-Policy") in {"credentialless", "require-corp"}, "缺少有效的 COEP")

    def asset(self, path, mimes=(), signature=None):
        headers, body = self.request("/ontosphere/" + path, limit=256)
        mime = headers.get_content_type()
        require(mime != "text/html" and (not mimes or mime in mimes), f"推理资源 MIME 不正确：{mime}")
        require(body and (signature is None or body.startswith(signature)), "资源为空或内容与类型不符")

    def check(self, name, callback):
        try:
            callback()
        except HTTPError as error:
            self.failures += 1
            print(f"[失败] {name}：HTTP {error.code}")
        except (ValueError, TypeError, URLError, OSError) as error:
            self.failures += 1
            print(f"[失败] {name}：{error}")
        else:
            print(f"[通过] {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="目标前端地址，例如 http://127.0.0.1:10086 或 https://assessment.example.net:10443")
    parser.add_argument("--timeout", type=float, default=15, help="单个 HTTP 操作超时秒数")
    parser.add_argument("--require-dl", action="store_true", help="要求可信访问地址及浏览器隔离响应头")
    parser.add_argument("--require-map", action="store_true", help="检查离线 GeoWebCache 地图")
    parser.add_argument("--min-fulltext", type=int, default=0, help="要求知识库至少有 N 条全文记录")
    args = parser.parse_args()
    parts = urlsplit(args.url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.path not in {"", "/"} or parts.username or parts.password or parts.query or parts.fragment:
        parser.error("请传入不含路径、用户名或参数的 HTTP(S) 前端地址")
    if args.timeout <= 0 or args.min_fulltext < 0:
        parser.error("超时须大于 0，全文数量不能为负数")

    app = Deployment(args.url, args.timeout)
    demo_path = "/ontology/ont_demo_qinglan"

    def page():
        headers, body = app.request(demo_path, limit=8192)
        require(headers.get_content_type() == "text/html" and b"/assets/" in body, "没有返回前端构建产物")

    def embedding():
        data = app.json("/api/knowledge/embed", {"texts": ["设备维护部署验收"]}).get("data", {})
        vectors = data.get("vectors") or []
        require(len(vectors) == 1 and len(vectors[0]) == data.get("dim") and len(vectors[0]) > 0, "本地嵌入模型未返回向量")

    def knowledge():
        stats = app.json("/api/knowledge/stats").get("data", {})
        chunks = stats.get("total_chunks")
        vectors = stats.get("qdrant_vectors")
        require(isinstance(chunks, int) and isinstance(vectors, int), "无法读取知识库分片和向量统计")
        require(chunks == vectors, f"分片和 Qdrant 向量数不一致（{chunks} / {vectors}），请检查数据迁移")

    def fulltext_files():
        count = app.json("/api/knowledge/literature/stats").get("data", {}).get("levels", {}).get("fulltext", 0)
        require(count >= args.min_fulltext, f"全文记录只有 {count} 条，要求至少 {args.min_fulltext} 条")
        checked = set()
        page_number = 1
        while len(checked) < args.min_fulltext:
            result = app.json(f"/api/knowledge/list?page_size=200&page={page_number}")
            rows = result.get("items") or []
            require(rows, "全文列表与统计不一致")
            for item in rows:
                if (item.get("literature") or {}).get("content_level") != "fulltext":
                    continue
                identifier = item.get("id", "")
                require(re.fullmatch(r"kb_lit_[a-f0-9]{20}", identifier), "全文记录标识无效")
                if identifier in checked:
                    continue
                headers, body = app.request(f"/api/knowledge/literature/{identifier[3:]}/pdf", limit=5)
                require(headers.get_content_type() == "application/pdf" and body == b"%PDF-", f"全文原件不可读：{identifier}")
                checked.add(identifier)
                if len(checked) >= args.min_fulltext:
                    break
            if page_number * 200 >= result.get("total", 0):
                break
            page_number += 1
        require(len(checked) >= args.min_fulltext, f"只验证了 {len(checked)} 个可读全文文件")

    def ipage():
        info = app.json("/api/ipage/health").get("data", {})
        require(info.get("status") == "healthy" and info.get("knowledgeService") == "ok", "态势页存储或知识库连接未就绪")

    def wms():
        _, body = app.request("/geowebcache/wms?SERVICE=WMS&REQUEST=GetCapabilities")
        require(b"WMT_MS_Capabilities" in body or b"WMS_Capabilities" in body, "未返回地图服务能力文档")

    app.check("门户路由", page)
    app.check("动态本体嵌入页", lambda: app.isolation("/ontosphere/", "text/html"))
    app.check("推理 Worker", lambda: app.asset("rdf-reasoner-konclude/worker.js", ("application/javascript", "text/javascript")))
    app.check("推理模块", lambda: app.asset("rdf-reasoner-konclude/konclude.mjs", ("application/javascript", "text/javascript")))
    app.check("WASM 资源", lambda: app.asset("rdf-reasoner-konclude/konclude.wasm", ("application/wasm",), b"\x00asm"))
    for rules in ("best-practice.n3", "owl-rl.n3"):
        app.check(f"规则资源 {rules}", lambda: app.asset("reasoning-rules/" + rules))
    if args.require_dl:
        app.check("完整推理访问条件", lambda: require(is_trusted_origin(parts), "局域网 HTTP 只能使用规则推理；请使用受信任的 HTTPS"))
        app.check("主页面跨源隔离", lambda: app.isolation(demo_path, "text/html"))
    app.check("本体数据接口", lambda: app.json("/api/ontology/stats"))
    app.check("知识库与向量数据", knowledge)
    if args.min_fulltext:
        app.check(f"{args.min_fulltext} 份 PDF 全文原件", fulltext_files)
    app.check("本地 BGE 嵌入模型", embedding)
    app.check("问答服务", lambda: app.json("/api/qa/sessions"))
    app.check("指标服务", lambda: app.json("/api/indicator/tree"))
    app.check("评估目录", lambda: app.json("/api/evaluation/skills"))
    app.check("管理服务", lambda: require(app.json("/api/admin/health").get("status") == "healthy", "管理服务未就绪"))
    app.check("态势页服务及依赖", ipage)
    if args.require_map:
        app.check("离线地图", wms)

    print(f"部署连通性检查：{app.failures} 项失败。此检查不替代浏览器实际推理或配置后的大模型测试。")
    return int(app.failures > 0)


if __name__ == "__main__":
    sys.exit(main())
