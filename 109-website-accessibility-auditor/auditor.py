"""
URL security validator (SSRF defense) and deterministic HTML accessibility auditor.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import urllib.request
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

ACCESSIBILITY_DISCLAIMER = (
    "Disclaimer: Automated HTML accessibility checks catch common structural issues "
    "(missing alt text, unlabeled inputs, heading skips) but cannot verify keyboard "
    "focus flows, color contrast in rendered CSS, or screen-reader comprehension. "
    "Passing automated checks does NOT guarantee full WCAG accessibility or legal compliance."
)


class TargetValidationError(ValueError):
    """Raised when a URL or HTML input is invalid or blocked for SSRF protection."""


@dataclass
class AccessibilityIssue:
    rule_id: str
    wcag_ref: str
    severity: str  # "critical", "serious", "moderate"
    element: str
    line: int
    message: str
    why_it_matters: str
    suggested_fix: str


@dataclass
class _Node:
    tag: str
    attrs: Dict[str, Optional[str]]
    line: int
    text_parts: List[str]
    children: List["_Node"]
    parent: Optional["_Node"] = None

    def full_text(self) -> str:
        parts = list(self.text_parts)
        for ch in self.children:
            parts.append(ch.full_text())
        return " ".join(" ".join(parts).split())


class _DOMBuilder(HTMLParser):
    VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node(tag="document", attrs={}, line=1, text_parts=[], children=[])
        self.stack: List[_Node] = [self.root]
        self.all_nodes: List[_Node] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): v for k, v in attrs}
        line, _ = self.getpos()
        parent = self.stack[-1]
        node = _Node(tag=tag_l, attrs=attr_map, line=line, text_parts=[], children=[], parent=parent)
        parent.children.append(node)
        self.all_nodes.append(node)
        if tag_l not in self.VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): v for k, v in attrs}
        line, _ = self.getpos()
        parent = self.stack[-1]
        node = _Node(tag=tag_l, attrs=attr_map, line=line, text_parts=[], children=[], parent=parent)
        parent.children.append(node)
        self.all_nodes.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        for idx in range(len(self.stack) - 1, 0, -1):
            if self.stack[idx].tag == tag_l:
                del self.stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.stack[-1].text_parts.append(data.strip())


def _is_forbidden_ip(ip_str: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_public_url(
    url: str,
    allowed_domains: Optional[Set[str]] = None,
    resolver: Optional[Callable[..., List[Any]]] = None,
) -> str:
    """
    Validate URL scheme, block localhost/internal hostnames, block private/link-local IPs,
    and optionally enforce an authorized domain allowlist.
    """
    cleaned = (url or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise TargetValidationError("Only 'http' and 'https' URLs are permitted.")
    if not parsed.hostname:
        raise TargetValidationError("URL must include a valid hostname.")

    host = parsed.hostname.lower().rstrip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local") or host.endswith(".internal"):
        raise TargetValidationError(f"Access to internal/local hostname '{host}' is blocked.")

    if allowed_domains is not None:
        norm_allowed = {d.lower().lstrip(".") for d in allowed_domains}
        if not any(host == d or host.endswith("." + d) for d in norm_allowed):
            raise TargetValidationError(f"Target domain '{host}' is not in the authorized allowlist.")

    # Direct IP literal check
    try:
        ipaddress.ip_address(host)
        if _is_forbidden_ip(host):
            raise TargetValidationError(f"Access to private/loopback/reserved IP '{host}' is blocked.")
        return cleaned
    except ValueError:
        pass

    # DNS resolution check to prevent DNS rebinding / internal IP resolution
    dns_fn = resolver or socket.getaddrinfo
    try:
        infos = dns_fn(host, None)
    except socket.gaierror as exc:
        raise TargetValidationError(f"Could not resolve hostname '{host}': {exc}") from exc

    resolved_ips = {item[4][0] for item in infos if item and len(item) >= 5}
    if not resolved_ips:
        raise TargetValidationError(f"Hostname '{host}' resolved to no addresses.")
    for ip_addr in resolved_ips:
        if _is_forbidden_ip(ip_addr):
            raise TargetValidationError(
                f"Hostname '{host}' resolved to restricted internal IP '{ip_addr}' (SSRF blocked)."
            )

    return cleaned


def fetch_public_html(url: str, allowed_domains: Optional[Set[str]] = None, timeout: int = 8) -> str:
    """Validate URL against SSRF rules and fetch HTML content safely."""
    safe_url = validate_public_url(url, allowed_domains=allowed_domains)
    req = urllib.request.Request(safe_url, headers={"User-Agent": "AccessibilityAuditor/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        if final_url != safe_url:
            validate_public_url(final_url, allowed_domains=allowed_domains)
        content_type = resp.headers.get("Content-Type", "").lower()
        if content_type and "html" not in content_type and "xml" not in content_type and "text" not in content_type:
            raise TargetValidationError(f"Target did not return HTML content (Content-Type: {content_type}).")
        raw = resp.read(2_000_000)
        return raw.decode("utf-8", errors="replace")


def load_local_html(file_path: str) -> str:
    if not os.path.exists(file_path):
        raise TargetValidationError(f"HTML file not found: {file_path}")
    if not file_path.lower().endswith((".html", ".htm")):
        raise TargetValidationError("Local audit file must have a .html or .htm extension.")
    with open(file_path, "r", encoding="utf-8", errors="replace") as handle:
        return handle.read()


def audit_html(html_content: str, source_label: str = "local.html") -> Dict[str, Any]:
    """Inspect HTML structure for common accessibility violations and produce a structured report."""
    if not html_content or not html_content.strip():
        raise TargetValidationError("HTML input cannot be empty.")

    builder = _DOMBuilder()
    builder.feed(html_content)
    builder.close()

    nodes = builder.all_nodes
    issues: List[AccessibilityIssue] = []

    # 1. Document language (<html lang="...">)
    html_nodes = [n for n in nodes if n.tag == "html"]
    if not html_nodes or not (html_nodes[0].attrs.get("lang") or "").strip():
        issues.append(
            AccessibilityIssue(
                rule_id="A11Y-LANG",
                wcag_ref="WCAG 3.1.1 (Level A)",
                severity="serious",
                element="<html>",
                line=html_nodes[0].line if html_nodes else 1,
                message="Document is missing a non-empty 'lang' attribute on <html>.",
                why_it_matters="Screen readers rely on the page language attribute to select the correct pronunciation voice.",
                suggested_fix='<html lang="en">',
            )
        )

    # 2. Page <title>
    title_nodes = [n for n in nodes if n.tag == "title"]
    if not title_nodes or not title_nodes[0].full_text():
        issues.append(
            AccessibilityIssue(
                rule_id="A11Y-TITLE",
                wcag_ref="WCAG 2.4.2 (Level A)",
                severity="moderate",
                element="<title>",
                line=title_nodes[0].line if title_nodes else 1,
                message="Document is missing a descriptive <title> element.",
                why_it_matters="Browser tabs and screen readers announce the page title first to orient users.",
                suggested_fix="<title>Descriptive Page Title</title>",
            )
        )

    # 3. <main> landmark check
    has_main = any(n.tag == "main" or (n.attrs.get("role") or "").lower() == "main" for n in nodes)
    if not has_main:
        issues.append(
            AccessibilityIssue(
                rule_id="A11Y-MAIN",
                wcag_ref="WCAG 1.3.1 / 2.4.1",
                severity="moderate",
                element="<main>",
                line=1,
                message="Page lacks a <main> landmark region.",
                why_it_matters="Keyboard and screen-reader users jump directly to main content via landmark navigation.",
                suggested_fix="Wrap primary page content in a single <main>...</main> element.",
            )
        )

    # 4. Images without alt text
    for img in [n for n in nodes if n.tag == "img"]:
        alt = img.attrs.get("alt")
        role = (img.attrs.get("role") or "").lower()
        aria_hidden = (img.attrs.get("aria-hidden") or "").lower()
        if alt is None and role not in {"presentation", "none"} and aria_hidden != "true":
            issues.append(
                AccessibilityIssue(
                    rule_id="A11Y-IMG-ALT",
                    wcag_ref="WCAG 1.1.1 (Level A)",
                    severity="critical",
                    element=f"<img src=\"{img.attrs.get('src', '')}\">",
                    line=img.line,
                    message="Image element is missing an 'alt' attribute.",
                    why_it_matters="Screen readers cannot convey visual information without alternative text; they may read raw filenames instead.",
                    suggested_fix='Add descriptive alt="Concise description" (or alt="" if purely decorative).',
                )
            )

    # 5. Form controls without accessible labels
    label_for_ids: Set[str] = {
        (n.attrs.get("for") or "").strip() for n in nodes if n.tag == "label" and n.attrs.get("for")
    }
    exempt_input_types = {"hidden", "submit", "button", "reset", "image"}

    def _has_wrapping_label(node: _Node) -> bool:
        cur = node.parent
        while cur is not None:
            if cur.tag == "label" and cur.full_text():
                return True
            cur = cur.parent
        return False

    for ctrl in [n for n in nodes if n.tag in {"input", "select", "textarea"}]:
        if ctrl.tag == "input" and (ctrl.attrs.get("type") or "text").lower() in exempt_input_types:
            continue
        ctrl_id = (ctrl.attrs.get("id") or "").strip()
        has_for = bool(ctrl_id and ctrl_id in label_for_ids)
        has_aria = bool((ctrl.attrs.get("aria-label") or "").strip() or (ctrl.attrs.get("aria-labelledby") or "").strip())
        has_title = bool((ctrl.attrs.get("title") or "").strip())
        if not (has_for or has_aria or has_title or _has_wrapping_label(ctrl)):
            issues.append(
                AccessibilityIssue(
                    rule_id="A11Y-FORM-LABEL",
                    wcag_ref="WCAG 1.3.1 / 4.1.2 (Level A)",
                    severity="critical",
                    element=f"<{ctrl.tag} name=\"{ctrl.attrs.get('name', '')}\">",
                    line=ctrl.line,
                    message=f"Form control <{ctrl.tag}> lacks an associated accessible label.",
                    why_it_matters="Placeholder text disappears on focus and is not reliably announced as a field label by assistive technologies.",
                    suggested_fix=f'Associate <label for="{ctrl_id or "field_id"}">Field Name</label> or add aria-label="...".',
                )
            )

    # 6. Heading hierarchy checks
    headings = [n for n in nodes if n.tag in {"h1", "h2", "h3", "h4", "h5", "h6"}]
    h1_count = sum(1 for h in headings if h.tag == "h1")
    if h1_count == 0:
        issues.append(
            AccessibilityIssue(
                rule_id="A11Y-H1-MISSING",
                wcag_ref="WCAG 1.3.1 / 2.4.6",
                severity="moderate",
                element="<h1>",
                line=1,
                message="Page has no <h1> heading.",
                why_it_matters="A single top-level <h1> establishes the primary page topic for screen-reader outline navigation.",
                suggested_fix="Add one descriptive <h1> heading at the start of <main>.",
            )
        )
    elif h1_count > 1:
        issues.append(
            AccessibilityIssue(
                rule_id="A11Y-H1-MULTIPLE",
                wcag_ref="WCAG 1.3.1",
                severity="moderate",
                element="<h1>",
                line=headings[1].line,
                message=f"Multiple <h1> headings detected ({h1_count}); prefer a single main <h1>.",
                why_it_matters="Multiple top-level headings can confuse document outline hierarchy.",
                suggested_fix="Use one <h1> for the main title and <h2>–<h6> for subsections.",
            )
        )

    prev_level: Optional[int] = None
    for h in headings:
        level = int(h.tag[1])
        if not h.full_text():
            issues.append(
                AccessibilityIssue(
                    rule_id="A11Y-HEADING-EMPTY",
                    wcag_ref="WCAG 2.4.6",
                    severity="serious",
                    element=f"<{h.tag}>",
                    line=h.line,
                    message=f"Empty heading <{h.tag}> has no text content.",
                    why_it_matters="Screen readers announce empty headings with no context.",
                    suggested_fix="Provide meaningful text inside the heading or remove the empty tag.",
                )
            )
        if prev_level is not None and level > prev_level + 1:
            issues.append(
                AccessibilityIssue(
                    rule_id="A11Y-HEADING-SKIP",
                    wcag_ref="WCAG 1.3.1 / 2.4.6",
                    severity="moderate",
                    element=f"<{h.tag}>",
                    line=h.line,
                    message=f"Heading level skipped from <h{prev_level}> to <h{level}>.",
                    why_it_matters="Users navigating by heading levels expect sequential hierarchy without skipped ranks.",
                    suggested_fix=f"Change <h{level}> to <h{prev_level + 1}> (or add intermediate <h{prev_level + 1}>).",
                )
            )
        prev_level = level

    # 7. Links and buttons without accessible names or vague link text
    vague_link_texts = {"click here", "here", "read more", "more", "link"}
    for link in [n for n in nodes if n.tag == "a"]:
        txt = link.full_text().strip().lower()
        aria = (link.attrs.get("aria-label") or "").strip()
        if not txt and not aria:
            issues.append(
                AccessibilityIssue(
                    rule_id="A11Y-LINK-EMPTY",
                    wcag_ref="WCAG 2.4.4 / 4.1.2 (Level A)",
                    severity="serious",
                    element=f"<a href=\"{link.attrs.get('href', '')}\">",
                    line=link.line,
                    message="Anchor <a> element has no accessible link text.",
                    why_it_matters="Empty links are announced simply as 'link' without explaining the destination.",
                    suggested_fix="Include descriptive link text or aria-label.",
                )
            )
        elif txt in vague_link_texts and not aria:
            issues.append(
                AccessibilityIssue(
                    rule_id="A11Y-LINK-VAGUE",
                    wcag_ref="WCAG 2.4.4",
                    severity="moderate",
                    element=f"<a>{link.full_text()}</a>",
                    line=link.line,
                    message=f"Non-descriptive link text '{link.full_text()}'.",
                    why_it_matters="Screen-reader users often browse a list of links out of context; 'click here' gives no destination clue.",
                    suggested_fix="Use meaningful destination text such as 'View accessibility guidelines'.",
                )
            )

    for btn in [n for n in nodes if n.tag == "button"]:
        if not btn.full_text() and not (btn.attrs.get("aria-label") or "").strip():
            issues.append(
                AccessibilityIssue(
                    rule_id="A11Y-BUTTON-EMPTY",
                    wcag_ref="WCAG 4.1.2 (Level A)",
                    severity="critical",
                    element="<button>",
                    line=btn.line,
                    message="Button <button> has no text content or aria-label.",
                    why_it_matters="Icon-only buttons without aria-label are unusable for blind screen-reader users.",
                    suggested_fix='Add text inside <button> or aria-label="Close dialog".',
                )
            )

    issues.sort(key=lambda i: (i.line, i.rule_id))
    penalty = sum(15 if i.severity == "critical" else (8 if i.severity == "serious" else 4) for i in issues)
    score = max(0, min(100, 100 - penalty))

    return {
        "source": source_label,
        "automated_score": score,
        "summary": {
            "total_issues": len(issues),
            "critical": sum(1 for i in issues if i.severity == "critical"),
            "serious": sum(1 for i in issues if i.severity == "serious"),
            "moderate": sum(1 for i in issues if i.severity == "moderate"),
            "images_inspected": sum(1 for n in nodes if n.tag == "img"),
            "form_controls_inspected": sum(1 for n in nodes if n.tag in {"input", "select", "textarea"}),
            "headings_inspected": len(headings),
        },
        "issues": [asdict(i) for i in issues],
        "disclaimer": ACCESSIBILITY_DISCLAIMER,
    }
