"""
chinese_engine.py
=================
Simplified ↔ Traditional Chinese conversion for EPUB, HTML, FB2 and TXT books.
Uses opencc-python-reimplemented (pure Python, bundled with the plugin).

Public API
----------
convert_epub_s2t(epub_path, output_path, variant, progress_callback) → (files_done, errors)
convert_html_s2t(html_path, output_path, variant)                    → (1, errors)
convert_fb2_s2t(fb2_path,  output_path, variant)                    → (chars_done, errors)
convert_txt_s2t(txt_path,  output_path, variant)                     → (chars_done, errors)
ensure_opencc()                                                       → bool
"""

import re
import os
import zipfile
import tempfile
import shutil


# ── Supported conversion variants ────────────────────────────────────────────

# Each entry: (opencc_variant, display_label, direction, description)
# direction: 's2t' = Simplified→Traditional, 't2s' = Traditional→Simplified
VARIANTS = [
    # Simplified → Traditional
    ('s2t',   'Generic Traditional (s2t)',
              's2t', 'Basic S→T mapping. Works for any simplified source. Fastest option.'),
    ('s2tw',  'Taiwan Traditional 正體 (s2tw)',
              's2t', 'Taiwan standard character set (正體). Recommended for Taiwan-published ebooks.'),
    ('s2twp', 'Taiwan Traditional 正體 — phrases (s2twp)',
              's2t', 'Taiwan Traditional + phrase-level vocabulary (e.g. 軟件→軟體). More accurate, slower.'),
    ('s2hk',  'Hong Kong Traditional 港式 (s2hk)',
              's2t', 'Hong Kong standard character set (港式繁體). Use for HK-published ebooks.'),
    # Traditional → Simplified (all produce Mainland China GB Simplified)
    ('t2s',   'Generic Simplified (t2s)',
              't2s', 'Basic T→S mapping. Works for any traditional source. Fastest option.'),
    ('tw2s',  'Taiwan Traditional → Simplified (tw2s)',
              't2s', 'Source is Taiwan Traditional (正體). Output is Mainland Simplified.'),
    ('tw2sp', 'Taiwan Traditional → Simplified — phrases (tw2sp)',
              't2s', 'Taiwan Traditional → Simplified + phrase-level vocabulary. More accurate, slower.'),
    ('hk2s',  'Hong Kong Traditional → Simplified (hk2s)',
              't2s', 'Source is Hong Kong Traditional (港式). Output is Mainland Simplified.'),
]

VARIANTS_S2T = [v for v in VARIANTS if v[2] == 's2t']
VARIANTS_T2S = [v for v in VARIANTS if v[2] == 't2s']


# ── OpenCC loader ─────────────────────────────────────────────────────────────

_converters = {}   # variant → opencc.OpenCC instance


def ensure_opencc():
    """Return True if opencc can be imported (loads from bundled deps if needed).

    Fully self-contained — does not rely on deps_loader so it works from any
    import context (including QThread workers).  Handles stale extraction
    caches that pre-date the opencc bundle being added to the zip.
    """
    try:
        import opencc   # noqa
        return True
    except ImportError:
        pass

    import sys as _sys, os as _os, zipfile as _zf
    import tempfile as _tmp, shutil as _sh

    def _find_plugin_zip():
        try:
            from calibre.utils.config import config_dir
            pdir = _os.path.join(config_dir, 'plugins')
            if _os.path.isdir(pdir):
                for fn in sorted(_os.listdir(pdir)):
                    if 'furigana' in fn.lower() and fn.endswith('.zip'):
                        return _os.path.join(pdir, fn)
        except Exception:
            pass
        for p in _sys.path:
            if isinstance(p, str) and p.endswith('.zip') and 'furigana' in p.lower():
                return p
        return None

    def _extract(zip_path, force=False):
        base   = _os.path.join(_tmp.gettempdir(), 'calibre_furigana_deps')
        marker = _os.path.join(base, '.extracted')
        if not force:
            # Cache valid only when: marker matches zip path AND opencc is present
            if _os.path.exists(marker):
                try:
                    with open(marker) as mf:
                        cached_path = mf.read().strip()
                    deps = _os.path.join(base, 'bundled_deps')
                    if (cached_path == zip_path
                            and _os.path.isdir(_os.path.join(deps, 'opencc'))):
                        return deps   # cache is good
                except Exception:
                    pass
            force = True   # missing marker, wrong path, or opencc absent
        try:
            with _zf.ZipFile(zip_path, 'r') as z:
                members = [n for n in z.namelist()
                           if n.startswith('bundled_deps/')]
                if not members:
                    return None
                if _os.path.exists(base):
                    _sh.rmtree(base, ignore_errors=True)
                _os.makedirs(base, exist_ok=True)
                z.extractall(base, members=members)
            with open(marker, 'w') as mf:
                mf.write(zip_path)
        except Exception:
            return None
        deps = _os.path.join(base, 'bundled_deps')
        return deps if _os.path.isdir(deps) else None

    zip_path = _find_plugin_zip()
    if zip_path:
        deps = _extract(zip_path)
        if deps:
            if deps not in _sys.path:
                _sys.path.insert(0, deps)
            try:
                import opencc   # noqa
                return True
            except ImportError:
                pass

    # Dev / test mode: bundled_deps sitting next to this file
    try:
        here    = _os.path.dirname(_os.path.abspath(__file__))
        bundled = _os.path.join(here, 'bundled_deps')
        if _os.path.isdir(bundled):
            if bundled not in _sys.path:
                _sys.path.insert(0, bundled)
            import opencc   # noqa
            return True
    except Exception:
        pass

    return False


def _get_converter(variant='s2tw'):
    """Return a cached opencc.OpenCC instance for the given variant."""
    if variant in _converters:
        return _converters[variant]
    if not ensure_opencc():
        raise ImportError(
            'opencc could not be loaded. '
            'Rebuild the plugin zip with opencc-python-reimplemented bundled '
            '(run setup_plugin.py after: pip3 install opencc-python-reimplemented).'
        )
    import opencc
    cc = opencc.OpenCC(variant)
    cc._furigana_variant = variant   # lets _convert_text gate s2twp-only overrides
    _converters[variant] = cc
    return cc


# ── False-positive guard: "的士" (taxi) phrase misfire ────────────────────────
# OpenCC's Taiwan "phrase" dictionaries (s2twp, tw2sp) map "的士" (the
# Cantonese/HK loanword for "taxi") to "計程車"/"计程车" as a fixed 2-character
# phrase, matched anywhere it occurs as a contiguous substring — including
# when "的" is really the possessive/attributive particle immediately
# preceding an unrelated word that happens to start with "士" (的士兵, "his/her
# soldiers", wrongly becomes 計程車兵). "的" never changes under any S<->T
# variant, so it's always safe to convert it separately from what follows —
# that stops the phrase matcher from ever seeing "的士" as one unit. Scoped to
# a curated list of common 士-initial words rather than a general
# segmentation fix, since that's the specific ambiguity class observed.
_SHI_INITIAL_WORDS = (
    '士兵', '士官', '士氣', '士气', '士紳', '士绅', '士卒', '士大夫',
    '士林', '士人', '士子', '士農工商', '士农工商', '士族',
)
_DE_SHI_SPLIT_RE = re.compile(
    r'(?<=的)(?=(?:' + '|'.join(_SHI_INITIAL_WORDS) + r'))'
)


# ── False-positive guard: adverbial "乍得" ("suddenly") vs. Chad ──────────────
# OpenCC's Taiwan phrase dictionary (s2twp) maps "乍得" -> "查德" because
# mainland China writes the country Chad as "乍得" and Taiwan as "查德". But
# "乍得" is also an ordinary adverb in web-novel prose ("乍得回過神"), where the
# swap is wrong. "乍" and "得" have no traditional variants, so leaving the
# pair literal is always safe. We protect every "乍得" EXCEPT when nearby text
# marks it as the country: a following place word or a preceding geography cue.
_CHAD_AFTER = (
    '共和国', '共和國', '湖', '盆地', '人', '政府', '总统', '總統', '军队', '軍隊',
    '首都', '境内', '境內', '北部', '南部', '东部', '東部', '西部', '中部',
    '边境', '邊境', '大使', '外交', '石油', '难民', '難民',
)
_CHAD_BEFORE = (
    '非洲', '尼日尔', '尼日爾', '喀麦隆', '喀麥隆', '苏丹', '蘇丹', '利比亚',
    '利比亞', '中非', '尼日利亚', '尼日利亞', '访问', '訪問', '前往', '来自',
    '來自', '援助', '在', '赴', '驻', '駐',
)


def _split_protecting_adverb_zhade(text):
    """Return [(segment, keep_literal)]; adverbial 乍得 is a keep-literal segment."""
    if '乍得' not in text:
        return [(text, False)]
    out, pos = [], 0
    for m in re.finditer('乍得', text):
        start, end = m.span()
        before, after = text[max(0, start - 4):start], text[end:end + 3]
        if (any(after.startswith(w) for w in _CHAD_AFTER) or
                any(before.endswith(w) for w in _CHAD_BEFORE)):
            continue
        if start > pos:
            out.append((text[pos:start], False))
        out.append(('乍得', True))
        pos = end
    if pos < len(text):
        out.append((text[pos:], False))
    return out


# ── Custom Taiwan vocabulary missing from OpenCC's phrase dictionaries ────────
# Simplified source phrase -> Taiwan Traditional output, applied before OpenCC
# for the Taiwan S→T variants only (HK keeps OpenCC's own output). Outputs
# must already be Traditional so OpenCC leaves them untouched.
_TW_CUSTOM_PHRASES = {
    '举报': '檢舉',
}
_TW_CUSTOM_VARIANTS = frozenset(['s2tw', 's2twp'])
_TW_CUSTOM_RE = re.compile('|'.join(map(re.escape, _TW_CUSTOM_PHRASES)))


def _apply_custom_phrases(text, converter):
    if getattr(converter, 'conversion', None) not in _TW_CUSTOM_VARIANTS:
        return text
    return _TW_CUSTOM_RE.sub(lambda m: _TW_CUSTOM_PHRASES[m.group()], text)


# ── Taiwan-usage overrides for s2twp ─────────────────────────────────────────
# s2twp's phrase table misses some mainland-only terms (数字专辑 → 數字專輯, but
# Taiwan says 數位專輯) and leaves others as mainland usage. Keys are Simplified
# source text; values are the final Traditional output, emitted LITERALLY (never
# re-fed through OpenCC — s2twp's phrase stage is keyed on Traditional and would
# re-convert some values, e.g. 數據 → 資料). Applied only for the 's2twp' variant,
# longest key first. Entries live in tw_overrides.json (shared with the app);
# add new cases there.
#
# Deliberately NOT listed (ambiguous without context, or fine already):
#   酒店 (hotel vs. tavern), 质量 (quality vs. physics mass), 数据 (數據/資料
#   both used in Taiwan — left to s2twp's default), 评论, 支持, 项目, 程序.
def _load_tw_overrides():
    """Load tw_overrides.json (shared with the Chinese Learning App; see
    docs/shared-overrides.md). Inside Calibre this module lives in the plugin
    zip (__file__ = ".../Furigana Ruby.zip/chinese_engine.py"), so read the
    zip directly; otherwise read the file next to this module. On failure we
    log and fall back to {} (plain s2twp) rather than breaking conversion."""
    import json
    import os
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        if os.path.isfile(here):          # running from inside the plugin zip
            import zipfile
            with zipfile.ZipFile(here) as zf:
                raw = zf.read('tw_overrides.json')
        else:
            with open(os.path.join(here, 'tw_overrides.json'), 'rb') as f:
                raw = f.read()
        data = json.loads(raw.decode('utf-8'))
        if data.get('schema_version') != 1:
            raise ValueError('unsupported tw_overrides schema_version')
        return dict(data['overrides'])
    except Exception as e:
        print('FuriganaRuby: could not load tw_overrides.json (%r); '
              'Taiwan overrides disabled' % (e,))
        return {}


_TW_OVERRIDES = _load_tw_overrides()
_TW_OVERRIDE_RE = re.compile(
    '|'.join(re.escape(k) for k in sorted(_TW_OVERRIDES, key=len, reverse=True))
    or '(?!)'
)


def _convert_with_overrides(seg, converter):
    """converter.convert(seg), with _TW_OVERRIDES emitted literally (s2twp only)."""
    if getattr(converter, '_furigana_variant', None) != 's2twp':
        return converter.convert(seg)
    out, pos = [], 0
    for m in _TW_OVERRIDE_RE.finditer(seg):
        if m.group() == '土豆' and seg[:m.start()].endswith(('天蚕', '天蠶')):
            continue   # pen name 天蚕土豆 (author), not the vegetable
        if m.start() > pos:
            out.append(converter.convert(seg[pos:m.start()]))
        out.append(_TW_OVERRIDES[m.group()])
        pos = m.end()
    if pos < len(seg):
        out.append(converter.convert(seg[pos:]))
    return ''.join(out)


def _convert_text(text, converter, overrides=False):
    """converter.convert(), guarded against the "的士"→taxi and adverbial
    "乍得"→"查德" (Chad) false positives. With overrides=True (chapter text
    only — never metadata such as authors/titles), also applies _TW_OVERRIDES
    for the s2twp variant."""
    out = []
    for piece in _DE_SHI_SPLIT_RE.split(_apply_custom_phrases(text, converter)):
        for seg, keep in _split_protecting_adverb_zhade(piece):
            out.append(seg if keep else (
                _convert_with_overrides(seg, converter) if overrides
                else converter.convert(seg)))
    return ''.join(out)


# ── HTML / XML text-node walker ───────────────────────────────────────────────
# Converts only text nodes — never touches tag names, attributes, or CSS/JS.

_SKIP_TAGS = frozenset(['script', 'style'])


def _convert_html_text_nodes(html, converter, overrides=False):
    """
    Walk HTML/XML as a token stream; run converter.convert() on every text
    node outside <script> and <style> blocks.
    """
    parts = re.split(r'(<[^>]+>|<!--.*?-->)', html, flags=re.DOTALL)
    result = []
    skip_depth = 0

    for part in parts:
        if part.startswith('<') or part.startswith('<!--'):
            result.append(part)
            if part.startswith('<!--'):
                continue
            m = re.match(r'<(/?)([A-Za-z][A-Za-z0-9]*)', part)
            if not m:
                continue
            is_closing    = m.group(1) == '/'
            tag           = m.group(2).lower()
            is_selfclosing = (not is_closing) and part.rstrip().endswith('/>')
            if tag in _SKIP_TAGS:
                if is_closing:
                    skip_depth = max(0, skip_depth - 1)
                elif not is_selfclosing:
                    skip_depth += 1
        else:
            if skip_depth == 0 and part:
                part = _convert_text(part, converter, overrides)
            result.append(part)

    return ''.join(result)


# ── EPUB processor ────────────────────────────────────────────────────────────

# File types inside the EPUB to convert (text content inside XML/HTML tags)
_CONVERT_EXTENSIONS = {'.xhtml', '.html', '.htm', '.opf', '.ncx', '.xml'}
# File types to leave completely untouched
_SKIP_EXTENSIONS    = {'.css', '.js', '.png', '.jpg', '.jpeg', '.gif',
                       '.svg', '.ttf', '.otf', '.woff', '.woff2', '.mp3',
                       '.mp4', '.smil'}


def convert_epub_s2t(epub_path, output_path, variant='s2tw',
                     progress_callback=None, target_lang=None):
    """
    Convert Simplified → Traditional Chinese in an EPUB file.

    Converts text nodes in all HTML, OPF, and NCX files.
    CSS, images, fonts and other binary assets are passed through unchanged.

    progress_callback(current, total, filename)
    target_lang: if set (e.g. 'zh-Hant', 'zh-Hans'), overwrites the
                 dc:language tag in the OPF so the result is correctly
                 classified on next open.

    Returns (files_converted, errors_list).
    """
    import re as _re
    converter = _get_converter(variant)

    tmp = tempfile.mktemp(suffix='.epub')
    shutil.copy2(epub_path, tmp)

    convert_ext = _CONVERT_EXTENSIONS
    files_converted = 0
    errors = []

    with zipfile.ZipFile(tmp, 'r') as zin:
        names    = zin.namelist()
        to_convert = [n for n in names
                      if os.path.splitext(n.lower())[1] in convert_ext]
        total     = len(to_convert)
        processed = 0
        out_tmp   = tempfile.mktemp(suffix='.epub')

        with zipfile.ZipFile(out_tmp, 'w', zipfile.ZIP_DEFLATED) as zout:
            for name in names:
                data = zin.read(name)
                ext  = os.path.splitext(name.lower())[1]

                if ext in convert_ext:
                    processed += 1
                    if progress_callback:
                        progress_callback(processed, total, name)
                    try:
                        text = data.decode('utf-8')
                        # Taiwan-usage overrides only for chapter files, never
                        # .opf/.ncx/.xml (author, title, TOC metadata)
                        text = _convert_html_text_nodes(
                            text, converter,
                            overrides=ext in ('.xhtml', '.html', '.htm'))
                        if target_lang and ext == '.opf':
                            text = _re.sub(
                                r'<dc:language[^>]*>[^<]*</dc:language>',
                                f'<dc:language>{target_lang}</dc:language>',
                                text, flags=_re.I)
                        data = text.encode('utf-8')
                        files_converted += 1
                    except Exception as e:
                        errors.append(f'{name}: {e}')

                if name == 'mimetype':
                    zout.writestr(zipfile.ZipInfo('mimetype'), data,
                                  compress_type=zipfile.ZIP_STORED)
                else:
                    zout.writestr(name, data)

    shutil.move(out_tmp, output_path)
    os.unlink(tmp)
    return files_converted, errors


# ── TXT processor ─────────────────────────────────────────────────────────────

def txt_encoding_candidates(path):
    """Encodings to try, in order, for a Chinese TXT file.

    A byte-order mark is authoritative: UTF-16 files (Windows Notepad "Unicode")
    can't be decoded by the utf-8/gb18030/big5 guesses and used to fall through
    to a lossy utf-8 decode that produced garbage. Shared with calibre-monitor.
    """
    try:
        with open(path, 'rb') as f:
            head = f.read(4)
    except OSError:
        head = b''
    if head.startswith(b'\xef\xbb\xbf'):
        return ('utf-8-sig',)
    if head.startswith((b'\xff\xfe', b'\xfe\xff')):
        return ('utf-16',)
    return ('utf-8', 'gb18030', 'big5')


_COMMON_HAN = frozenset('的一是不了在人有我他这這个個中大来來上们們说說道')


def decode_txt(path):
    """Decode a Chinese TXT file, or return None if no encoding fits.

    One stray byte makes every strict decode fail. Decoding such a GB18030 or
    Big5 file as UTF-8 with errors='replace' turns the whole book into U+FFFD,
    so pick the encoding that damages almost nothing and reads as Chinese.
    """
    candidates = txt_encoding_candidates(path)
    with open(path, 'rb') as f:
        data = f.read()
    for enc in candidates:
        try:
            text = data.decode(enc)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    else:
        decoded = [data.decode(enc, errors='replace') for enc in candidates]
        text = max(decoded, key=lambda t: sum(c in _COMMON_HAN for c in t)
                   - t.count('\ufffd'))
        if text.count('\ufffd') > max(3, len(text) // 1000):
            return None
    # same newline handling as reading in text mode
    return text.replace('\r\n', '\n').replace('\r', '\n')


def convert_txt_s2t(txt_path, output_path, variant='s2tw'):
    """
    Convert Simplified ↔ Traditional Chinese in a plain-text file.

    Returns (char_count, errors_list).
    """
    converter = _get_converter(variant)
    errors = []
    try:
        text = decode_txt(txt_path)
        if text is None:
            # Unreadable: keep the original bytes rather than destroy them
            shutil.copyfile(txt_path, output_path)
            return 0, ['unknown text encoding - file left unconverted']
        converted = _convert_text(text, converter, overrides=True)
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(converted)
        return len(text), errors
    except Exception as e:
        return 0, [str(e)]


def convert_string_s2t(text, variant='s2tw'):
    """Convert a plain string from Simplified to Traditional Chinese."""
    return _convert_text(text, _get_converter(variant))


# ── HTML processor ────────────────────────────────────────────────────────────

def convert_html_s2t(html_path, output_path, variant='s2tw'):
    """
    Convert Simplified ↔ Traditional Chinese in a standalone HTML file.

    Uses the same token-walker as the EPUB processor so tags, attributes,
    scripts and styles are left untouched.

    Returns (1, errors_list) on success.
    """
    converter = _get_converter(variant)
    errors = []
    try:
        with open(html_path, 'r', encoding='utf-8', errors='replace') as f:
            content = f.read()
        result = _convert_html_text_nodes(content, converter, overrides=True)
        with open(output_path, 'w', encoding='utf-8') as f:
            f.write(result)
        return 1, errors
    except Exception as e:
        return 0, [str(e)]


# ── FB2 processor ─────────────────────────────────────────────────────────────

def _fb2_encoding(fb2_path):
    """Read the encoding declared in the FB2's XML header, default utf-8."""
    try:
        with open(fb2_path, 'rb') as f:
            header = f.read(200)
        m = re.match(rb"<\?xml[^>]+encoding=[\"']([^\"']+)[\"']", header)
        if m:
            return m.group(1).decode('ascii', errors='ignore').lower()
    except Exception:
        pass
    return 'utf-8'


def convert_fb2_s2t(fb2_path, output_path, variant='s2tw'):
    """
    Convert Simplified ↔ Traditional Chinese in an FB2 (FictionBook2) file.

    FB2 is well-formed XML so the same HTML token-walker handles it correctly —
    element tags, XML declarations and attributes are left untouched; only
    text nodes are converted.  The original file encoding is preserved.

    Returns (char_count, errors_list).
    """
    converter = _get_converter(variant)
    errors = []
    try:
        encoding = _fb2_encoding(fb2_path)
        with open(fb2_path, 'r', encoding=encoding, errors='replace') as f:
            content = f.read()
        result = _convert_html_text_nodes(content, converter)
        with open(output_path, 'w', encoding=encoding) as f:
            f.write(result)
        return len(content), errors
    except Exception as e:
        return 0, [str(e)]
