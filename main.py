
import re
import html
import logging
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://news.creaders.net"
LIST_URL = "https://news.creaders.net/breaking/"
FEED_FILE = "feed.xml"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/132.0 Safari/537.36"
    ),
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}

MAX_ITEMS = 100

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)


def get_soup(url):
    response = requests.get(
        url,
        headers=HEADERS,
        timeout=30
    )
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "utf-8"
    return BeautifulSoup(response.text, "html.parser")


def clean_text(value):
    if not value:
        return ""
    return re.sub(r"\s+", " ", html.unescape(value)).strip()


def get_article_links(soup):
    articles = {}
    pattern = re.compile(
        r"/[^/]+/\d{4}/\d{2}/\d{2}/\d+\.html"
    )

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()

        if not pattern.search(href):
            continue

        title = clean_text(a.get_text(" ", strip=True))

        if not title or len(title) < 4:
            continue

        url = urljoin(BASE_URL, href)

        if url not in articles:
            articles[url] = title

    return list(articles.items())


def get_article_content(url, fallback_title):
    try:
        soup = get_soup(url)

        title = fallback_title

        h1 = soup.find("h1")
        if h1:
            candidate = clean_text(h1.get_text(" ", strip=True))
            if candidate:
                title = candidate

        # 优先使用网页原有摘要
        native_summary = ""

        for selector in [
            ("meta", {"property": "og:description"}),
            ("meta", {"name": "description"}),
            ("meta", {"name": "twitter:description"}),
        ]:
            tag = soup.find(*selector)
            if tag and tag.get("content"):
                candidate = clean_text(tag["content"])
                if len(candidate) >= 20:
                    native_summary = candidate
                    break

        # 提取正文段落
        paragraphs = []

        for p in soup.find_all("p"):
            text = clean_text(p.get_text(" ", strip=True))

            if len(text) < 20:
                continue

            if any(x in text for x in [
                "相关新闻", "分享给", "责任编辑",
                "发表评论", "Copyright"
            ]):
                continue

            if text not in paragraphs:
                paragraphs.append(text)

        # 正文备用提取
        if not paragraphs:
            for selector in [
                "article",
                ".article-content",
                ".content",
                "#content",
                ".news-content",
            ]:
                container = soup.select_one(selector)
                if container:
                    paragraphs = [
                        clean_text(p.get_text(" ", strip=True))
                        for p in container.find_all("p")
                        if len(clean_text(p.get_text(" ", strip=True))) >= 20
                    ]
                    if paragraphs:
                        break

        body = "\n".join(paragraphs)

        # 摘要规则：
        # 先使用网页原有摘要；
        # 没有原有摘要时，结合正文不同位置概括主要内容。
        if native_summary:
            summary = native_summary
        elif paragraphs:
            selected = []

            if len(paragraphs) <= 3:
                selected = paragraphs
            else:
                selected = [
                    paragraphs[0],
                    paragraphs[len(paragraphs) // 2],
                    paragraphs[-1]
                ]

            summary = " ".join(selected)
            summary = summary[:650]

        else:
            summary = fallback_title

        return title, summary, body

    except Exception as e:
        logging.warning("文章抓取失败：%s，原因：%s", url, e)
        return fallback_title, fallback_title, ""


def make_rss(items):
    rss = ET.Element("rss", {
        "version": "2.0",
        "{" + "http://www.w3.org/XML/1998/namespace" + "}lang": "zh-CN"
    })

    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = "看中国网 - 突发新闻"
    ET.SubElement(channel, "link").text = LIST_URL
    ET.SubElement(channel, "description").text = (
        "万维读者网即时新闻栏目，自建 RSS 订阅源"
    )
    ET.SubElement(channel, "language").text = "zh-CN"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(
        datetime.now(timezone.utc)
    )

    ET.SubElement(
        channel, "generator"
    ).text = "GitHub Actions Creaders RSS"

    for item in items:
        node = ET.SubElement(channel, "item")

        ET.SubElement(node, "title").text = item["title"]
        ET.SubElement(node, "link").text = item["url"]
        ET.SubElement(node, "guid", {"isPermaLink": "true"}).text = item["url"]

        ET.SubElement(
            node, "description"
        ).text = item["summary"]

        if item.get("body"):
            content = ET.SubElement(
                node,
                "{http://purl.org/rss/1.0/modules/content/}encoded"
            )
            content.text = item["body"]

        ET.SubElement(
            node, "pubDate"
        ).text = format_datetime(item["date"])

    return ET.ElementTree(rss)


def main():
    logging.info("=" * 55)
    logging.info("开始抓取看中国网突发新闻")
    logging.info("=" * 55)

    soup = get_soup(LIST_URL)
    links = get_article_links(soup)

    logging.info("栏目中找到 %d 篇新闻链接", len(links))

    if not links:
        raise RuntimeError(
            "没有识别到新闻链接，停止生成，避免覆盖有效 RSS。"
        )

    items = []
    seen = set()

    for index, (url, fallback_title) in enumerate(
        links[:MAX_ITEMS], 1
    ):
        if url in seen:
            continue

        seen.add(url)

        logging.info(
            "正在抓取第 %d/%d 篇：%s",
            index, min(len(links), MAX_ITEMS), fallback_title
        )

        title, summary, body = get_article_content(
            url, fallback_title
        )

        # 从文章链接提取日期
        match = re.search(
            r"/(\d{4})/(\d{2})/(\d{2})/",
            url
        )

        if match:
            try:
                pub_date = datetime(
                    int(match.group(1)),
                    int(match.group(2)),
                    int(match.group(3)),
                    tzinfo=timezone.utc
                )
            except ValueError:
                pub_date = datetime.now(timezone.utc)
        else:
            pub_date = datetime.now(timezone.utc)

        items.append({
            "title": title,
            "url": url,
            "summary": summary,
            "body": body,
            "date": pub_date
        })

    if not items:
        raise RuntimeError("没有成功获取任何新闻，停止生成 RSS。")

    tree = make_rss(items)
    ET.indent(tree, space="  ")

    tree.write(
        FEED_FILE,
        encoding="utf-8",
        xml_declaration=True
    )

    logging.info("=" * 55)
    logging.info("RSS 生成成功")
    logging.info("新闻总数：%d", len(items))
    logging.info("输出文件：%s", FEED_FILE)
    logging.info("=" * 55)


if __name__ == "__main__":
    main()
