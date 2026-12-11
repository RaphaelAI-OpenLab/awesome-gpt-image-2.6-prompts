"""CMS-synced GPT Image 2.6 materials: storage contract, validation, and rendering."""

from __future__ import annotations

import datetime as dt
import re
from urllib.parse import urlsplit

from common import (
    GENERATED_MARKER, ROOT, code_block, html_attr, localized, md_link, md_text,
    md_url, read_json, render_gallery_cta,
)
from i18n import DETAIL_LANGUAGES, detail_language, filename, ui
from presentation import language_nav

CMS_MATERIALS_PATH = "content/cms-materials.json"
DEFAULT_MEDIA_BASE_URL = "https://awesome.raphael.app/materials/"
HOME_CARD_LIMIT = 6
HOME_TABLE_LIMIT = 20
MAX_SSR_BYTES = 96_000
ARCHIVE_PAGE_SIZE = 80
UTC_PLUS_8 = dt.timezone(dt.timedelta(hours=8))


def utf8_bytes(text: str) -> int:
    """Return UTF-8 byte size for GitHub SSR and truncation checks."""
    return len(text.encode("utf-8"))


def all_cases_doc_path(language: str, page: int = 1) -> str:
    suffix = ".zh-CN.md" if detail_language(language) == "zh-CN" else ".md"
    stem = "ALL_CASES" if page == 1 else f"ALL_CASES-page-{page}"
    return f"docs/{stem}{suffix}"


def category_doc_path(category_id: str, language: str, page: int = 1) -> str:
    suffix = ".zh-CN.md" if detail_language(language) == "zh-CN" else ".md"
    stem = category_id if page == 1 else f"{category_id}-page-{page}"
    return f"categories/{stem}{suffix}"


def full_prompts_doc_path(language: str, page: int = 1) -> str:
    suffix = ".zh-CN.md" if detail_language(language) == "zh-CN" else ".md"
    stem = "FULL_PROMPTS" if page == 1 else f"FULL_PROMPTS-page-{page}"
    return f"docs/{stem}{suffix}"


def _render_pager(page: int, total_pages: int, path_fn, language: str) -> str:
    if total_pages <= 1:
        return ""
    zh = detail_language(language) == "zh-CN"
    bits: list[str] = []
    if page > 1:
        bits.append(md_link("← 上一页" if zh else "← Previous", path_fn(page - 1).rsplit("/", 1)[-1]))
    bits.append(f"第 {page} / {total_pages} 页" if zh else f"Page {page} of {total_pages}")
    if page < total_pages:
        bits.append(md_link("下一页 →" if zh else "Next →", path_fn(page + 1).rsplit("/", 1)[-1]))
    return " · ".join(bits)


def _paginate_by_bytes(items: list, max_per_page: int, render_fn, limit_bytes: int = MAX_SSR_BYTES) -> list[str]:
    if not items:
        rendered = render_fn([], 1, 1, 1)
        if utf8_bytes(rendered) > limit_bytes:
            raise RuntimeError(f"Empty catalog page exceeded {limit_bytes} UTF-8 bytes.")
        return [rendered]
    chunks: list[list] = []
    idx = 0
    total = len(items)
    while idx < total:
        size = min(max_per_page, total - idx)
        while size >= 1:
            candidate = render_fn(items[idx:idx + size], len(chunks) + 1, max(len(chunks) + 2, 99), idx + 1)
            if utf8_bytes(candidate) <= limit_bytes:
                break
            size -= 1
        if size < 1:
            raise RuntimeError(f"Single catalog row at index {idx} exceeded {limit_bytes} UTF-8 bytes.")
        chunks.append(items[idx:idx + size])
        idx += size
    total_pages = len(chunks)
    pages: list[str] = []
    cursor = 1
    for pno, chunk in enumerate(chunks, 1):
        rendered = render_fn(chunk, pno, total_pages, cursor)
        if utf8_bytes(rendered) > limit_bytes:
            raise RuntimeError(f"Paginated catalog page {pno} exceeded {limit_bytes} UTF-8 bytes.")
        pages.append(rendered)
        cursor += len(chunk)
    return pages


def _prompt_status_cell(item: dict, language: str) -> str:
    zh = language == "zh-CN"
    prompt_info = item.get("prompt") or {}
    status = prompt_info.get("status")
    if status == "source-only" and prompt_info.get("url"):
        return md_link("原帖提示词" if zh else "Source prompt", prompt_info["url"])
    if status == "original":
        return "原创提示词" if zh else "Original"
    if status == "unverified":
        return "提示词公开状态待核验" if zh else "Prompt availability unverified"
    return "未公开" if zh else "Not public"


def render_paginated_catalogs(
    config: dict,
    cases: list[dict],
    cms_items: list[dict],
    full_prompts: list[dict],
    language: str,
    cms_stats,
) -> dict:
    """Generate paginated docs/ALL_CASES*.md, docs/FULL_PROMPTS*.md, and categories/*.md under MAX_SSR_BYTES."""
    from source_cases import page_path
    zh = language == "zh-CN"
    choose = lambda en, cn: cn if zh else en
    alt_lang = "en" if zh else "zh-CN"
    alt_label = "English" if alt_lang == "en" else "简体中文"
    home_file = filename(language)
    cms_unique = uncurated_cms_materials(cases, cms_items)
    matched_count = len(cms_items) - len(cms_unique)
    total_unique = len(cases) + len(cms_unique)
    featured_rank = {cid: i for i, cid in enumerate(config["presentation"].get("featured_case_ids") or [])}
    cat_labels = {cat["id"]: localized(cat["label"], language) for cat in config["categories"]}
    fallback_dt = dt.datetime.fromisoformat(config["presentation"]["updated_at"])
    effective_dt = (cms_stats.synced_at if cms_stats else fallback_dt).astimezone(dt.timezone.utc)
    updated_str = f"`{effective_dt:%Y-%m-%d %H:%M:%S} UTC` / `{effective_dt.astimezone(UTC_PLUS_8):%Y-%m-%d %H:%M:%S} UTC+8`"
    cms_total = cms_stats.count if cms_stats else len(cms_items)
    summary_line = choose(
        f"Unique cases: **{total_unique}** ({len(cases)} curated + {len(cms_unique)} new CMS) · CMS synced: **{cms_total}**"
        + (f" ({matched_count} matched curated)" if matched_count else "")
        + f" · Last sync: {updated_str}",
        f"去重案例总数：**{total_unique}**（{len(cases)} 精选 + {len(cms_unique)} CMS 新增） · CMS 同步记录：**{cms_total}**"
        + (f"（{matched_count} 条与精选同源合并）" if matched_count else "")
        + f" · 最后同步：{updated_str}",
    )

    result = {}

    def _curated_row(entry: dict, idx: int, include_cat: bool) -> str:
        title = localized(entry["title"], language)
        anchor = f'<a id="source-case-{entry["id"]}"></a>'
        title_link = anchor + md_link(title, "../" + page_path(entry, language))
        src = entry.get("source") or {}
        author = md_text(src.get("author") or "—")
        if src.get("author_url") and src.get("author"):
            author = md_link(src["author"], src["author_url"])
        source_link = md_link(choose("Post", "原帖"), src["url"]) if src.get("url") and str(src["url"]).startswith("https://") else md_link(choose("Detail", "详情"), "../" + page_path(entry, language))
        prompt_cell = _prompt_status_cell(entry, language)
        if include_cat:
            return f"| {idx} | {choose('Curated', '精选')} | {title_link} | {md_text(cat_labels.get(entry['category'], entry['category']))} | {author} | {source_link} |"
        return f"| {idx} | {choose('Curated', '精选')} | {title_link} | {author} | {prompt_cell} | {source_link} |"

    def _cms_row(entry: dict, idx: int, include_cat: bool) -> str:
        title_link = md_link(entry["title"], "../" + cms_page_path(entry, language))
        author = md_link(entry["author"], entry["author_url"]) if entry.get("author") and entry.get("author_url") else md_text(entry.get("author") or "—")
        links = []
        if entry.get("source_url"):
            links.append(md_link(choose("Post", "原帖"), entry["source_url"]))
        if entry.get("image_url"):
            links.append(md_link("R2", entry["image_url"]))
        source_cell = " · ".join(links) if links else "—"
        if include_cat:
            return f"| {idx} | {entry['added_at']} | {title_link} | {md_text(cat_labels.get(entry['category'], entry['category']))} | {author} | {source_cell} |"
        prompt_cell = md_link(choose("Detail", "详情页"), "../" + cms_page_path(entry, language))
        return f"| {idx} | {entry['added_at']} | {title_link} | {author} | {prompt_cell} | {source_cell} |"

    all_entries = [("cms", item) for item in cms_unique] + [("curated", item) for item in cases]

    def _render_all(chunk: list, page: int, total_pages: int, start_idx: int) -> str:
        pager = _render_pager(page, total_pages, lambda p: all_cases_doc_path(language, p), language)
        lines = [
            GENERATED_MARKER,
            "",
            f"# 🚀 {choose('All GPT Image 2.6 Cases', 'GPT Image 2.6 全部案例索引')} ({total_unique})",
            "",
            md_link(choose("← Back to README", "← 返回首页 README"), f"../{home_file}")
            + " · "
            + md_link(alt_label, all_cases_doc_path(alt_lang, 1).rsplit("/", 1)[-1]),
            "",
            summary_line,
            "",
        ]
        if pager:
            lines.extend([pager, ""])
        if chunk:
            lines.extend([
                f"| # | {choose('Added / Type', '日期 / 类型')} | {choose('Example', '案例')} | {choose('Category', '分类')} | {choose('Author', '作者')} | {choose('Original source', '原始来源')} |",
                "| ---: | --- | --- | --- | --- | --- |",
            ])
            for offset, (kind, entry) in enumerate(chunk):
                idx = start_idx + offset
                lines.append(_cms_row(entry, idx, True) if kind == "cms" else _curated_row(entry, idx, True))
        else:
            lines.append(choose("No cases published yet.", "暂未发布案例。"))
        if pager:
            lines.extend(["", pager])
        lines.append("")
        return "\n".join(lines)

    for pno, content in enumerate(_paginate_by_bytes(all_entries, ARCHIVE_PAGE_SIZE, _render_all), 1):
        result[ROOT / all_cases_doc_path(language, pno)] = content

    for cat in config["categories"]:
        cid = cat["id"]
        label = localized(cat["label"], language)
        curated_group = sorted(
            [item for item in cases if item["category"] == cid],
            key=lambda item: (0 if item["id"] in featured_rank else 1, featured_rank.get(item["id"], 0)),
        )
        cms_group = [item for item in cms_unique if item["category"] == cid]
        cat_entries = [("curated", item) for item in curated_group] + [("cms", item) for item in cms_group]

        def _render_cat(chunk: list, page: int, total_pages: int, start_idx: int, _cid: str = cid, _label: str = label, _cur: int = len(curated_group), _cms: int = len(cms_group)) -> str:
            pager = _render_pager(page, total_pages, lambda p: category_doc_path(_cid, language, p), language)
            lines = [
                GENERATED_MARKER,
                "",
                f"# {md_text(_label)} ({_cur + _cms})",
                "",
                " · ".join([
                    md_link(choose("← Back to README", "← 返回首页 README"), f"../{home_file}"),
                    md_link(choose("All cases", "全部案例索引"), "../" + all_cases_doc_path(language, 1)),
                    md_link(alt_label, category_doc_path(_cid, alt_lang, 1).rsplit("/", 1)[-1]),
                ]),
                "",
                choose(
                    f"Total: **{_cur + _cms}** ({_cur} curated + {_cms} new CMS) · Last sync: {updated_str}",
                    f"本分类合计：**{_cur + _cms}**（{_cur} 精选 + {_cms} CMS 新增） · 最后同步：{updated_str}",
                ),
                "",
            ]
            if pager:
                lines.extend([pager, ""])
            if chunk:
                lines.extend([
                    f"| # | {choose('Added / Type', '日期 / 类型')} | {choose('Example', '案例')} | {choose('Author', '作者')} | {choose('Prompt', '提示词')} | {choose('Original source', '原始来源')} |",
                    "| ---: | --- | --- | --- | --- | --- |",
                ])
                for offset, (kind, entry) in enumerate(chunk):
                    idx = start_idx + offset
                    lines.append(_cms_row(entry, idx, False) if kind == "cms" else _curated_row(entry, idx, False))
            else:
                lines.append(choose("No source-linked cases in this category yet.", "此分类尚无来源案例。"))
            if pager:
                lines.extend(["", pager])
            lines.append("")
            return "\n".join(lines)

        for pno, content in enumerate(_paginate_by_bytes(cat_entries, ARCHIVE_PAGE_SIZE, _render_cat), 1):
            result[ROOT / category_doc_path(cid, language, pno)] = content

    if full_prompts:
        def _render_prompts(chunk: list, page: int, total_pages: int, start_idx: int) -> str:
            pager = _render_pager(page, total_pages, lambda p: full_prompts_doc_path(language, p), language)
            lines = [
                GENERATED_MARKER,
                "",
                f"# 📝 {choose('Full Curated Prompts', '精选完整提示词索引')} ({len(full_prompts)})",
                "",
                " · ".join([
                    md_link(choose("← Back to README", "← 返回首页 README"), f"../{home_file}"),
                    md_link(choose("All cases", "全部案例索引"), "../" + all_cases_doc_path(language, 1)),
                    md_link(alt_label, full_prompts_doc_path(alt_lang, 1).rsplit("/", 1)[-1]),
                ]),
                "",
                f"| # | {choose('Prompt', '提示词')} | {choose('Category', '分类')} | {choose('Variant', '版本')} | {choose('Author', '作者')} |",
                "| ---: | --- | --- | --- | --- |",
            ]
            for offset, item in enumerate(chunk):
                idx = start_idx + offset
                title = localized(item["title"], language)
                route = f"../cases/{item['id']}/{home_file}"
                cat_label = md_text(cat_labels.get(item["category"], item["category"]))
                variant = md_text((item.get("model") or {}).get("variant") or "—")
                author = md_text((item.get("source") or {}).get("author") or "—")
                lines.append(f'| {idx} | <a id="case-{item["id"]}"></a>{md_link(title, route)} | {cat_label} | `{variant}` | {author} |')
            if pager:
                lines.extend(["", pager])
            lines.append("")
            return "\n".join(lines)

        for pno, content in enumerate(_paginate_by_bytes(full_prompts, ARCHIVE_PAGE_SIZE, _render_prompts), 1):
            result[ROOT / full_prompts_doc_path(language, pno)] = content

    return result


def media_base_url(config: dict) -> str:
    cms = config.get("cms") or {}
    base = str(cms.get("media_base_url") or DEFAULT_MEDIA_BASE_URL).strip()
    return base if base.endswith("/") else base + "/"


def is_approved_cms_media_url(url: str, config: dict) -> bool:
    if not isinstance(url, str) or not url.strip():
        return False
    base = media_base_url(config)
    if not url.startswith(base):
        return False
    parts = urlsplit(url)
    return (
        parts.scheme == "https"
        and bool(parts.hostname)
        and not parts.username
        and not parts.query
        and not parts.fragment
        and not re.search(r"[\s<>]", url)
    )


def read_cms_store() -> dict:
    path = ROOT / CMS_MATERIALS_PATH
    if not path.is_file():
        return {
            "collection": "materials",
            "cms_base_url": "",
            "media_base_url": DEFAULT_MEDIA_BASE_URL,
            "synced_at": None,
            "total_cms_records": 0,
            "items": [],
        }
    return read_json(CMS_MATERIALS_PATH)


def read_cms_materials() -> list[dict]:
    store = read_cms_store()
    items = store.get("items") or []
    return [item for item in items if isinstance(item, dict)]


def uncurated_cms_materials(cases: list[dict], cms_items: list[dict] | None = None) -> list[dict]:
    """Return CMS items not already covered by a published curated source-case."""
    items = read_cms_materials() if cms_items is None else cms_items
    curated_ids = {item["id"] for item in cases if item.get("id")}
    return [item for item in items if item.get("matched_curated_case_id") not in curated_ids]


def render_cms_category_table(items: list[dict], language: str) -> list[str]:
    """Render compact per-category CMS index rows inside #category-* sections."""
    if not items:
        return []
    c = lambda en, cn=None: ui(en, cn, language)
    zh = language == "zh-CN"
    choose = lambda en, cn: cn if zh else en
    lines = [
        f"#### {c('CMS materials', 'CMS 素材总数')} ({len(items)})",
        "",
        f"| {c('Added', '收录日期')} | {c('Example', '案例')} | {c('Author', '作者')} | {c('Original source', '原始来源')} |",
        "| --- | --- | --- | --- |",
    ]
    for item in items:
        detail_route = cms_page_path(item, language)
        title_link = md_link(item["title"], detail_route)
        author_cell = md_link(item["author"], item["author_url"]) if item.get("author") and item.get("author_url") else md_text(item.get("author") or "—")
        links = []
        if item.get("source_url"):
            links.append(md_link(choose("Post", "原帖"), item["source_url"]))
        if item.get("image_url"):
            links.append(md_link("R2", item["image_url"]))
        source_cell = " · ".join(links) if links else "—"
        lines.append(f"| {item['added_at']} | {title_link} | {author_cell} | {source_cell} |")
    lines.append("")
    return lines


def cms_page_path(item: dict, language: str) -> str:
    return f"cases/{item['id']}/{filename(detail_language(language))}"


def validate_cms_materials(config: dict, cases: list[dict], prompts: list[dict], errors: list[str]) -> None:
    path = ROOT / CMS_MATERIALS_PATH
    if not path.is_file():
        return
    try:
        store = read_json(CMS_MATERIALS_PATH)
    except (OSError, ValueError) as exc:
        errors.append(f"{CMS_MATERIALS_PATH}: {exc}")
        return
    if not isinstance(store, dict):
        errors.append(f"{CMS_MATERIALS_PATH}: expected an object")
        return

    categories = {cat["id"] for cat in config["categories"]}
    used_ids = {item["id"] for item in cases if item.get("id")} | {item["id"] for item in prompts if item.get("id")}
    seen_ids: set[str] = set()
    seen_cms_ids: set[str] = set()

    total = store.get("total_cms_records")
    if not isinstance(total, int) or isinstance(total, bool) or total < 0:
        errors.append(f"{CMS_MATERIALS_PATH}.total_cms_records: expected non-negative integer")

    synced_at = store.get("synced_at")
    if synced_at is not None:
        try:
            parsed = dt.datetime.fromisoformat(synced_at)
            if parsed.utcoffset() != dt.timedelta(0):
                raise ValueError("UTC required")
        except (TypeError, ValueError):
            errors.append(f"{CMS_MATERIALS_PATH}.synced_at: expected ISO 8601 UTC timestamp or null")

    items = store.get("items")
    if not isinstance(items, list):
        errors.append(f"{CMS_MATERIALS_PATH}.items: expected an array")
        return

    for idx, item in enumerate(items):
        label = f"cms-materials[{idx}]"
        if not isinstance(item, dict):
            errors.append(f"{label}: expected an object")
            continue
        item_id = item.get("id", "")
        if not isinstance(item_id, str) or not re.fullmatch(r"cms-[a-z0-9][a-z0-9-]*", item_id):
            errors.append(f"{label}.id: expected slug starting with 'cms-'")
        elif item_id in seen_ids or item_id in used_ids:
            errors.append(f"{label}.id: duplicate ID {item_id!r}")
        else:
            seen_ids.add(item_id)

        cms_id = item.get("cms_id", "")
        if not isinstance(cms_id, str) or not cms_id.strip():
            errors.append(f"{label}.cms_id: required")
        elif cms_id in seen_cms_ids:
            errors.append(f"{label}.cms_id: duplicate CMS ID {cms_id!r}")
        else:
            seen_cms_ids.add(cms_id)

        if not isinstance(item.get("title"), str) or not item["title"].strip():
            errors.append(f"{label}.title: required non-empty text")
        if not isinstance(item.get("prompt"), str) or not item["prompt"].strip():
            errors.append(f"{label}.prompt: required non-empty text")
        if item.get("category") not in categories:
            errors.append(f"{label}.category: unknown category {item.get('category')!r}")

        image_url = item.get("image_url")
        if image_url is not None and not is_approved_cms_media_url(image_url, config):
            errors.append(f"{label}.image_url: must stay under approved R2 prefix {media_base_url(config)}")

        for url_key in ("source_url", "author_url"):
            val = item.get(url_key)
            if val is not None:
                parts = urlsplit(str(val))
                if parts.scheme != "https" or not parts.hostname or parts.username or re.search(r"[\s<>]", str(val)):
                    errors.append(f"{label}.{url_key}: expected HTTPS URL or null")

        added_at = item.get("added_at")
        if not isinstance(added_at, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", added_at):
            errors.append(f"{label}.added_at: expected YYYY-MM-DD")


def render_cms_detail(item: dict, config: dict, language: str) -> str:
    """Render standalone bilingual Markdown case page for a CMS-synced item."""
    if language not in DETAIL_LANGUAGES:
        raise ValueError("Untranslated CMS details must route to English or Simplified Chinese")
    zh = language == "zh-CN"
    choose = lambda en, cn: cn if zh else en
    root_prefix = "../../"
    home = "../../README.zh-CN.md" if zh else "../../README.md"
    cat_map = {cat["id"]: localized(cat["label"], language) for cat in config["categories"]}
    cat_label = cat_map.get(item["category"], item["category"])

    lines = [
        GENERATED_MARKER,
        "",
        f"# {md_text(item['title'])}",
        "",
        md_link(choose("← Back to all cases", "← 返回全部案例"), f"{home}#cms-latest"),
        "",
        language_nav(language, prefix=root_prefix, detail=True),
        "",
        f"**{choose('Creator-reported model', '作者自报模型')} · CMS** · `{cat_label}` · {item['added_at']}",
        "",
    ]

    if item.get("image_url"):
        img_url = item["image_url"]
        alt = html_attr(item["title"])
        lines += [
            f"## {choose('Images / GIFs', '图片 / GIF')}",
            "",
            f'<a href="{html_attr(img_url)}"><img src="{html_attr(img_url)}" alt="{alt}" width="700" /></a>',
            "",
            md_link(choose("View image at original source", "查看 R2 高清原图"), img_url),
            "",
        ]

    lines += [
        f"## {choose('Original prompt', '原始提示词')}",
        "",
        code_block(item["prompt"]),
        "",
        f"## {choose('Attribution and verification', '来源与核对信息')}",
        "",
        f"- ID: `{item['id']}` (CMS: `{item['cms_id']}`)",
    ]

    if item.get("author"):
        author_md = md_link(item["author"], item["author_url"]) if item.get("author_url") else md_text(item["author"])
        lines.append(f"- {choose('Author: ', '作者：')}{author_md}")
    if item.get("source_url"):
        lines.append(f"- {md_link(choose('Original source', '原始来源'), item['source_url'])}")
    if item.get("r2_object_key"):
        lines.append(f"- R2: `{item['r2_object_key']}`")
    if item.get("tags"):
        lines.append(f"- Tags: {', '.join(f'`{md_text(tag)}`' for tag in item['tags'])}")
    lines.append(f"- {choose('Collected: ', '收录：')}{item['added_at']} (UTC)")
    if item.get("matched_curated_case_id"):
        curated_route = f"../{item['matched_curated_case_id']}/{filename(language)}"
        lines.append(f"- {md_link(choose('Source details', '关联精选案例详情'), curated_route)}")
    if item.get("notes"):
        lines += ["", f"> {md_text(item['notes'])}"]

    lines += [
        "",
        render_gallery_cta(config, language, item["id"]),
        "",
        choose(
            "Attribution does not grant a media license. Repository MIT terms do not cover third-party outputs. Media is served via external R2 storage rather than committed into Git.",
            "标注来源不等于取得素材许可。仓库 MIT 协议不覆盖第三方输出；媒体文件通过外部 R2 外链提供，不存入 Git 仓库。",
        ),
        "",
    ]
    return "\n".join(lines)


def render_cms_home_section(config: dict, items: list[dict], language: str) -> list[str]:
    """Render compact CMS feed in root README without risking GitHub's 512 KB cap."""
    if not items:
        return []

    c = lambda en, cn=None: ui(en, cn, language)
    cat_map = {cat["id"]: localized(cat["label"], language) for cat in config["categories"]}
    lines = [
        '<a id="cms-latest"></a>',
        "",
        "## 🆕 " + c("Recently added", "最近收录") + f" ({len(items)})",
        "",
    ]

    if language not in DETAIL_LANGUAGES:
        lines += [
            md_link(c("Recently added", "最近收录") + f" ({len(items)}) →", "README.md#cms-latest"),
            "",
        ]
        return lines

    zh = language == "zh-CN"
    choose = lambda en, cn: cn if zh else en
    lines += [
        choose(
            f"Automatically synced from Directus CMS (`content/cms-materials.json`). Images load directly from first-party R2 links without bloating Git; every entry has a standalone detail page under `cases/cms-*/`.",
            f"由 GitHub Actions 从 Directus CMS 自动拉取至 `content/cms-materials.json`。图片均使用第一方 R2 外链加载不撑爆仓库，每条素材都在 `cases/cms-*/` 生成独立详情页。",
        ),
        "",
    ]

    featured_cms = items[:HOME_CARD_LIMIT]
    lines.append("<table>")
    for start in range(0, len(featured_cms), 2):
        lines.append("<tr>")
        for item in featured_cms[start:start + 2]:
            detail_route = cms_page_path(item, language)
            title_esc = html_attr(item["title"])
            prompt_snippet = item["prompt"].strip().replace("\n", " ")
            if len(prompt_snippet) > 140:
                prompt_snippet = prompt_snippet[:137].rstrip() + "…"
            img_html = ""
            if item.get("image_url"):
                img_html = f'<a href="{html_attr(detail_route)}"><img src="{html_attr(item["image_url"])}" alt="{title_esc}" width="360" /></a><br />'
            meta_bits = [html_attr(cat_map.get(item["category"], item["category"])), html_attr(item["added_at"])]
            if item.get("author"):
                meta_bits.append(html_attr(item["author"]))
            lines.append(
                f'<td width="50%" valign="top">{img_html}'
                f'<strong><a href="{html_attr(detail_route)}">{title_esc}</a></strong><br />'
                f'<sub>{" · ".join(meta_bits)}</sub><br />'
                f'<sub>{html_attr(prompt_snippet)}</sub></td>'
            )
        if len(featured_cms[start:start + 2]) == 1:
            lines.append('<td width="50%"></td>')
        lines.append("</tr>")
    lines += ["</table>", ""]

    table_items = items[:HOME_TABLE_LIMIT]
    lines += [
        f"| # | {c('Added', '收录日期')} | {c('Example', '案例')} | {c('Category', '分类')} | {c('Author', '作者')} | {c('Original source', '原始来源')} |",
        "| ---: | --- | --- | --- | --- | --- |",
    ]
    for idx, item in enumerate(table_items, 1):
        detail_route = cms_page_path(item, language)
        title_link = md_link(item["title"], detail_route)
        cat_label = md_text(cat_map.get(item["category"], item["category"]))
        author_cell = md_link(item["author"], item["author_url"]) if item.get("author") and item.get("author_url") else md_text(item.get("author") or "—")
        links = []
        if item.get("source_url"):
            links.append(md_link(choose("Post", "原帖"), item["source_url"]))
        if item.get("image_url"):
            links.append(md_link("R2", item["image_url"]))
        source_cell = " · ".join(links) if links else "—"
        lines.append(f"| {idx} | {item['added_at']} | {title_link} | {cat_label} | {author_cell} | {source_cell} |")

    if len(items) > HOME_TABLE_LIMIT:
        all_doc = all_cases_doc_path(language, 1)
        lines += [
            "",
            choose(
                f"Showing the latest {HOME_TABLE_LIMIT} of {len(items)} synced CMS items. Browse the [complete paginated archive]({all_doc}) or raw JSON in [`content/cms-materials.json`](content/cms-materials.json).",
                f"上方展示最新 {HOME_TABLE_LIMIT} / {len(items)} 条 CMS 同步素材；完整记录请查看[分页总索引]({all_doc})或 [`content/cms-materials.json`](content/cms-materials.json)。",
            ),
        ]
    lines.append("")
    return lines
