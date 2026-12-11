"""Locale coverage, honest fallback, safe local badges and canonical destinations."""
import copy
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from common import ROOT, load_data, localized, read_json, repo_url
from i18n import LANGUAGES, DETAIL_LANGUAGES, LANGUAGE_NAMES, filename, messages, ui
from build_readme import outputs, render_readme
from source_cases import read_cases, page_path, render_detail
from presentation import asset_outputs, language_nav, repo_badges
from validate import validate_config, validate_locales


class PresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config, cls.prompts = load_data()
        cls.cases = read_cases()

    def test_sixteen_real_readme_routes(self):
        self.assertEqual(len(LANGUAGES), 16)
        self.assertEqual(len({filename(lang) for lang in LANGUAGES}), 16)
        generated = outputs(self.config, self.prompts)
        for lang in LANGUAGES:
            path = ROOT / filename(lang)
            self.assertIn(path, generated)
            self.assertEqual(path.read_text(), generated[path])

    def test_navigation_links_all_languages_and_marks_one_current(self):
        for lang in LANGUAGES:
            nav = language_nav(lang)
            self.assertEqual(len(re.findall('<a href=', nav)), 16)
            self.assertEqual(nav.count('-current.svg'), 1)
            self.assertIn(f'language-{lang}-current.svg', nav)
            for code in LANGUAGES:
                self.assertIn(f'href="{filename(code)}"', nav)
                self.assertTrue((ROOT / filename(code)).is_file())

    def test_gallery_browse_button_opens_the_prompt_gallery(self):
        for language in LANGUAGES:
            with self.subTest(language=language):
                text = render_readme(self.config, self.prompts, language)
                gallery = text.split('<a id="gallery"></a>', 1)[1].split('<a id="categories"></a>', 1)[0]
                self.assertNotIn('gpt-image-2-6-prompts-20261113.jpg', gallery)
                self.assertNotIn('raphael-homepage-20261110.png', gallery)
                links = re.findall(r'https://raphael\.app/[^\s)]+', gallery)
                targets = {parse_qs(urlsplit(url).query).get('utm_content', [''])[0]: url for url in links}
                target = urlsplit(targets['top_cta'])
                self.assertEqual(target.path, '/gpt-image-2-6-prompts')
                self.assertEqual(parse_qs(target.query)['utm_term'], [language])
                label = ui('Browse the {brand} {model} prompt gallery', '浏览 {brand} {model} 提示词图库', language).format(brand='Raphael', model='GPT Image 2.6')
                self.assertIn('**[👉 ' + label + '](', gallery)

    def test_case_details_never_map_an_unknown_language_to_chinese(self):
        for lang in LANGUAGES:
            route = page_path(self.cases[0], lang)
            expected = 'README.zh-CN.md' if lang == 'zh-CN' else 'README.md'
            self.assertTrue(route.endswith('/' + expected))
            self.assertTrue((ROOT / route).is_file())
            if lang not in DETAIL_LANGUAGES:
                with self.assertRaises(ValueError):
                    render_detail(self.cases[0], lang)
                text = render_readme(self.config, self.prompts, lang)
                notice = 'This language edition translates the repository interface. Full case details are currently available in English and Simplified Chinese.'
                self.assertIn(ui(notice, language=lang), text)

    def test_every_locale_has_all_ui_messages_and_placeholders(self):
        errors=[]
        validate_locales(errors)
        self.assertEqual(errors, [])
        for lang in LANGUAGES:
            self.assertEqual(set(messages(lang)), set(messages('en')))
            self.assertEqual(ui('Visit {brand} ↗', language=lang).count('{brand}'), 1)
        with self.assertRaises(KeyError):
            ui('This UI key has not been translated', language='ja-JP')

    def test_missing_translation_is_a_validation_error(self):
        original = read_json
        def missing(path):
            data = original(path)
            if path == 'content/locales/ja-JP.json':
                data = copy.deepcopy(data)
                del data['messages']['Languages']
            return data
        errors=[]
        with patch('validate.read_json', side_effect=missing):
            validate_locales(errors)
        self.assertTrue(any('ja-JP' in e and 'exactly match' in e for e in errors))

    def test_new_case_text_keeps_english_without_blocking_hourly_collection(self):
        text='A newly collected source description not yet translated.'
        for lang in LANGUAGES:
            self.assertEqual(localized({'en':text},lang),text)

    def test_unverified_prompt_label_is_translated_with_existing_detail_fallback(self):
        item = copy.deepcopy(self.cases[0])
        item['prompt'] = {'status': 'unverified', 'url': None}
        key = 'Prompt availability unverified'
        config = copy.deepcopy(self.config)
        config['presentation']['featured_case_ids'] = [item['id']]
        with patch('homepage.read_cases', return_value=[item]), patch('homepage.read_cms_materials', return_value=[]):
            for lang in LANGUAGES:
                with self.subTest(lang=lang):
                    translation = messages(lang)[key]
                    text = render_readme(config, [], lang)
                    self.assertIn(translation, text)
                    self.assertIn(page_path(item, lang), text)
                    self.assertIn(f'| 📝 {messages(lang)["Total prompts"]} | **0** |', text)
                    if lang != 'en':
                        self.assertNotEqual(translation, key)
                        self.assertNotIn(key, text)

    def test_compact_statistics_count_prompt_entries_and_displayed_featured_cards(self):
        config = copy.deepcopy(self.config)
        config['presentation'].update(featured_limit=1, updated_at='2026-11-12T08:02:32Z')
        with_prompts = copy.deepcopy(next(item for item in self.cases if item['prompt'].get('entries') and item['media']))
        entry = copy.deepcopy(with_prompts['prompt']['entries'][0])
        with_prompts['prompt']['entries'] = [entry, copy.deepcopy(entry)]
        without_prompts = copy.deepcopy(next(item for item in self.cases if not item['prompt'].get('entries')))
        config['presentation']['featured_case_ids'] = [with_prompts['id']]
        with patch('homepage.read_cases', return_value=[with_prompts, without_prompts]), patch('homepage.read_cms_materials', return_value=[]):
            text = render_readme(config, [], 'zh-CN')
        statistics = text.split('<a id="statistics"></a>', 1)[1].split('<a id="featured"></a>', 1)[0]
        self.assertEqual(len(re.findall(r'^\| [📝⭐🔄]', statistics, flags=re.MULTILINE)), 3)
        self.assertIn('| **指标** | **数量** |', statistics)
        self.assertIn('| 📝 提示词总数 | **2** |', statistics)
        self.assertIn('| ⭐ 精选 | **1** |', statistics)
        self.assertIn('| 🔄 最后更新 | **2026年11月12日星期四 UTC 08:02:32** |', statistics)
        self.assertNotIn('来源数量不代表复现次数', statistics)
        self.assertNotIn('最近来源核对', statistics)

    def test_statistics_update_time_requires_a_utc_timestamp(self):
        for timestamp in ('2026-11-12', '2026-11-12T16:02:32+08:00', 'invalid', None):
            with self.subTest(timestamp=timestamp):
                config = copy.deepcopy(self.config)
                config['presentation']['updated_at'] = timestamp
                errors = []
                validate_config(config, errors)
                self.assertTrue(any('presentation.updated_at' in error for error in errors))

    def test_shared_anchors_and_case_inventory_are_preserved(self):
        from cms_materials import MAX_SSR_BYTES
        generated = outputs(self.config, self.prompts)
        en_text = generated[ROOT / 'README.md']
        reference = set(re.findall(r'<a id="([^"]+)"', en_text))
        core_sections = {
            'top', 'gallery', 'categories', 'contents', 'about', 'api-quickstart',
            'statistics', 'featured', 'all-cases', 'using', 'contribute',
            'license', 'acknowledgements', 'star-history',
        }
        for lang in LANGUAGES:
            text = generated[ROOT / filename(lang)]
            self.assertLessEqual(len(text.encode('utf-8')), MAX_SSR_BYTES, lang)
            anchors = re.findall(r'<a id="([^"]+)"', text)
            self.assertEqual(len(anchors), len(set(anchors)))
            self.assertTrue(core_sections.issubset(set(anchors)), lang)
            if lang in DETAIL_LANGUAGES:
                self.assertEqual(set(anchors), reference)
            else:
                self.assertIn('README.md#all-cases', text)
                for category in self.config['categories']:
                    self.assertIn(f'README.md#category-{category["id"]}', text)

    def test_seo_keywords_api_quickstart_featured_prompts_and_mit_license(self):
        en_text = render_readme(self.config, self.prompts, 'en')
        for phrase in (
            'ChatGPT Images 2.6',
            'GPT-Image-2.6 Flare vs Sunburst',
            'Native GIF Prompts',
            'SVG Vector Prompts',
            'Markup-Guided Editing',
            'gpt-image-2.6-flare',
            'gpt-image-2.6-sunburst',
            'https://api.openai.com/v1/images/generations',
        ):
            self.assertIn(phrase, en_text)
        by_id = {case['id']: case for case in self.cases}
        for case_id in self.config['presentation']['featured_case_ids']:
            self.assertTrue(by_id[case_id]['prompt'].get('entries'), f'Featured case {case_id} must include a copyable prompt')
        license_text = (ROOT / 'LICENSE').read_text(encoding='utf-8')
        self.assertTrue(license_text.startswith('MIT License\n'))

    def test_local_navigation_is_inert_and_repository_badges_use_live_sources(self):
        for path, content in asset_outputs().items():
            root=ET.fromstring(content)
            self.assertTrue(root.tag.endswith('svg'))
            self.assertGreater(float(root.attrib['width']),0)
            self.assertNotIn('<script',content)
            self.assertNotIn('href=',content)
            self.assertNotIn('<image',content)
            self.assertEqual(path.read_text(),content)
        badges=repo_badges(self.config,'en')
        self.assertNotIn('passing',badges.lower())
        self.assertIn('https://awesome.re/badge.svg',badges)
        self.assertIn('https://img.shields.io/github/stars/RaphaelAI-OpenLab/awesome-gpt-image-2.6-prompts?style=social',badges)
        self.assertIn(repo_url(self.config)+'/actions/workflows/validate.yml/badge.svg?branch=main',badges)
        self.assertIn('https://img.shields.io/badge/License-MIT-lightgrey.svg',badges)
        self.assertNotIn('YouMind-OpenLab',badges)

    def test_canonical_repository_and_real_issue_templates(self):
        self.assertEqual(self.config['project']['repository_owner'],'RaphaelAI-OpenLab')
        for lang in LANGUAGES:
            text=render_readme(self.config,self.prompts,lang)
            self.assertNotIn('github.com/netlogs/',text)
            self.assertIn('(CONTRIBUTING.md)',text)
            self.assertIn(repo_url(self.config)+'/issues/new?template=report-problem.yml',text)
        self.assertIn(repo_url(self.config)+'/issues/new?template=submit-case.yml',(ROOT/'CONTRIBUTING.md').read_text())
        for template in ['submit-case.yml','report-problem.yml']:
            self.assertTrue((ROOT/'.github/ISSUE_TEMPLATE'/template).is_file())
        self.assertIn('CODE · MIT', messages('en'))

    def test_featured_gif_has_its_own_image_link_and_separate_case_title(self):
        class Links(HTMLParser):
            def __init__(self):
                super().__init__()
                self.links = []
                self.current = None

            def handle_starttag(self, tag, attrs):
                if tag == 'a':
                    self.current = {'href': dict(attrs).get('href'), 'tags': [], 'text': ''}
                    self.links.append(self.current)
                elif self.current is not None:
                    self.current['tags'].append(tag)

            def handle_endtag(self, tag):
                if tag == 'a':
                    self.current = None

            def handle_data(self, text):
                if self.current is not None:
                    self.current['text'] += text

        item = next(case for case in self.cases if case['id'] == 'docs-lantern-gif')
        media = item['media'][0]
        config = copy.deepcopy(self.config)
        config['presentation']['featured_case_ids'] = [item['id']]
        with patch('homepage.read_cases', return_value=[item]), patch('homepage.read_cms_materials', return_value=[]):
            for language in LANGUAGES:
                text = render_readme(config, self.prompts, language)
                featured = text.split('<a id="featured"></a>', 1)[1].split('<a id="all-cases"></a>', 1)[0]
                parser = Links()
                parser.feed(featured)
                image_link = next(link for link in parser.links if 'img' in link['tags'])
                self.assertEqual(image_link['href'], media['path'])
                self.assertEqual(image_link['tags'], ['img'])
                from cms_materials import category_doc_path
                prefix = category_doc_path(item['category'], language, 1)
                self.assertIn(f'### 1. [{localized(item["title"], language)}]({prefix}#source-case-{item["id"]})', featured)
                self.assertLess(featured.index('src="' + media['path'] + '"'), featured.index('```'))
                self.assertLess(featured.rfind('```'), featured.rfind(item['source']['author']))


if __name__=='__main__': unittest.main()
