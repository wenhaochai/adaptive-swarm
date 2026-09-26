"""Edge-case texts beyond OWT (curly punctuation after words, long digit runs, CJK, emoji,
byte-fallback scripts, control characters, very long and repeated units, text denser than OWT). Data only."""
from __future__ import annotations

import random

EDGE = [
    # upstream tests/tokenizers/test_hf_parity.py TEXTS
    "Hello", "Hello world", "The quick brown fox jumps over the lazy dog.", "1234567890", "12 345 6789",
    "3.14159", " ", "   leading and trailing spaces   ", "don't they'LL we'Ve THEY'RE it'S",
    "café résumé naïve", "emoji: 😒🌍🎉", "mixed: hello 世界 🌎", "١٢٣٤٥ ٦٧",
    "def foo(x: int) -> int:\n    return x + 1\n", "import os\nos.path.join('a', 'b')",
    'SELECT * FROM users WHERE id = 1;', '{"key": "value", "num": 123, "arr": [1, 2, 3]}',
    "https://example.com/path?query=value&other=123#fragment", "\n", "\n\n\n", "\t\t", "hi!\n\ndef",
    "hello  \n\n  ", "x \n\n ", "a" * 500, "hello " * 100, "\r\n\r\n", "日本語テスト", "Mixed   whitespace \t\n mess",
    "null byte \x00 inside", "'quotes' \"double\" `backticks`", " " * 20 + "indented", "word nbsp",
    "zero​width", "<s>special</s> <unk> markup", "▁literal metaspace in input",
    # curly quotes / dashes / ellipsis directly after a word (U+2019, U+201C/D, U+2013/4, U+2026)
    "I don’t know. It’s a well–known fact.",
    "“Quoted” text — with dashes – and ellipses… and ‘single’ quotes.",
    "He said: “don’t”, she said: ‘won’t’; they’re—well—fine…",
    "rock’n’roll isn’t dead ’til it’s dead",
    "don’t " * 500,
    " well–known" * 300,
    "It’s" * 200,
    # digits
    "1" * 1000,
    "12345678901234567890" * 50,
    "3.14159265358979323846264338327950288419716939937510" * 20,
    "The price is $1,234,567.89 (≈ €1.1M) — up 12.5% YoY.",
    # CJK / other scripts
    "中文测试。这是一个很长的中文句子，用来测试字节回退和分词器在中日韩文字上的行为。" * 20,
    "日本語のテキストとカタカナ、ひらがな、漢字の混在。" * 20,
    "한국어 텍스트도 테스트합니다. " * 20,
    "Здравствуйте, это тест кириллицы. " * 20,
    "مرحبا بكم في اختبار النص العربي. " * 20,
    # emoji and byte-fallback-heavy text (dense: up to 1 token per byte)
    "😀😃😄😁😆😅😂🤣🥲☺️😊😇🙂🙃😉😌😍🥰😘" * 20,
    "👩‍👩‍👧‍👦👨🏽‍💻🏳️‍🌈🇺🇸🇯🇵" * 30,
    "𓀀𓀁𓀂𓀃𓀄𓀅" * 50,
    "ꙮ" * 300,
    ("ꙮ" * 200 + " ") * 3,
    ("𓀀" * 64 + " word ") * 4,
    # control characters and whitespace runs
    "\x01\x02\x03\x7f control \x1b[31mred\x1b[0m \r\n\r\n",
    "tab\tseparated\tvalues\n" * 50,
    "    " * 100 + "deep indent",
    "\n" * 200,
    " " * 500,
    "a b c d e f g h i j k l m n o p q r s t u v w x y z " * 40,
    "before <|endoftext|> after",
    "URL: https://example.com/" + "a/" * 200,
    "x" * 5000,
    "Mixed: café naïve résumé coöperate façade Ångström " * 30,
]


def dense_text(seed: int, n: int) -> str:
    rng = random.Random(seed)
    blocks = [(0x4E00, 0x9FFF), (0x3040, 0x30FF), (0xAC00, 0xD7A3), (0x1F300, 0x1F64F), (0x13000, 0x1342F),
              (0x0400, 0x04FF), (0x0600, 0x06FF), (0x2000, 0x206F), (0x0021, 0x007E)]
    out = []
    for _ in range(n):
        lo, hi = rng.choice(blocks)
        out.append(chr(rng.randint(lo, hi)))
        if rng.random() < 0.08:
            out.append(" ")
    return "".join(out)


EDGE += [dense_text(s, 20000) for s in range(3)]

# Decimal digits of several scripts. The vocabulary has multi-digit tokens for some of them
# (e.g. "২০২", "۱۹", "２００", "१९", "①②"), so how number runs are split into groups of 3 shows up
# in the token ids only for such scripts, not for e.g. Arabic-Indic.
DIGITS = ["0123456789", "٠١٢٣٤٥٦٧٨٩", "۰۱۲۳۴۵۶۷۸۹", "०१२३४५६७८९", "০১২৩৪৫৬৭৮৯",
          "０１２３４５６７８９", "①②③④⑤⑥⑦⑧⑨⑩", "¹²³⁴⁵⁶⁷⁸⁹⁰", "〇一二三四五六七八九"]
EDGE += [" ".join(d[: k] + d[::-1][: k] for k in range(1, 11)) + " " + d * 7 + "年 " + d[:4] for d in DIGITS]

