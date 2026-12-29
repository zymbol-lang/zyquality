#!/usr/bin/env python3
"""Extract every diagnostic an engine can emit, and diff the three inventories.

Why this exists
---------------
Comparing engines by running the corpus only finds the messages the corpus
happens to trigger. That found about thirty; the engines between them define
several hundred. A message no test reaches is exactly the one that will be wrong
when a user finally reaches it, and the corpus cannot grow to cover them all,
because most are reached only by malformed programs.

So this reads the SOURCE instead: every string that is prose addressed to a
reader, in all three engines, whether or not any test has ever hit it.

Two mistakes this file exists to not repeat
-------------------------------------------
1. **Anchoring on constructor names.** The first version harvested only literals
   following `Diagnostic::error(`, `new ZyError(` and friends. It missed every
   message built inside a helper — `tuple_immutable_msg`, `missing_key_msg` —
   which are precisely the ones that were unified by hand and most deserve
   checking. It reported `cannot modify tuple` as existing in zyjs and not in
   Rust, which is the opposite of true.

2. **Regex to the first placeholder.** `format!("expected {}, got {}")` and
   ```expected ${a}, got ${b}``` are the same message, but a regex that stops at
   the first `{` splits them. That produced 54 false differences.

So: read balanced literals, join adjacent concatenations, and keep anything that
reads like a sentence. Over-collecting is harmless — the signal is which prose
exists in one engine and not the other.
"""
import io, os, re, sys

def read_literal(src, i):
    """Read the string literal at src[i]. Returns (text, index-after)."""
    q, out, i = src[i], [], i + 1
    while i < len(src):
        c = src[i]
        if c == '\\':
            out.append(src[i:i+2]); i += 2; continue
        if c == q:
            return ''.join(out), i + 1
        out.append(c); i += 1
    return ''.join(out), i

def all_literals(src, quotes):
    """Every string literal, with adjacent `+`-concatenations joined."""
    return [text for text, _ in literals_at(src, quotes)]

def literals_at(src, quotes):
    """Every string literal as (text, index where it starts), with adjacent
    `+`-concatenations joined.

    Joining matters: zyjs builds its longer messages as several template pieces,
    and comparing only the first piece makes an identical message look different.
    The index is there so `harvest` can read what the literal is an argument OF.
    """
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c == '/' and i + 1 < n and src[i+1] == '/':          # line comment
            while i < n and src[i] != '\n': i += 1
            continue
        if c == '/' and i + 1 < n and src[i+1] == '*':          # block comment
            i = src.find('*/', i); i = n if i < 0 else i + 2; continue
        # A Rust CHAR literal, skipped whole. `'"'` is the one that mattered:
        # the scanner read its inner double quote as the start of a string and
        # swallowed source until the next one, which is how Rust code — 
        # `') { self.advance(); // consume first #` — turned up in an inventory
        # of prose. A lexer is full of `'"'`, so this hit the lexer hardest.
        if c == "'" and "'" not in quotes:
            if i + 2 < n and src[i+1] == '\\':
                j = i + 2
                while j < n and src[j] != "'": j += 1
                i = j + 1; continue
            if i + 2 < n and src[i+2] == "'":
                i += 3; continue
        if c in quotes:
            text, j = read_literal(src, i)
            # join `"a" + "b"` / `"a"\n  "b"` runs
            while True:
                k = j
                while k < n and src[k] in ' \t\r\n': k += 1
                if k < n and src[k] == '+':
                    k += 1
                    while k < n and src[k] in ' \t\r\n': k += 1
                if k < n and src[k] in quotes:
                    more, j2 = read_literal(src, k)
                    text += more; j = j2; continue
                break
            out.append((text, i)); i = j; continue
        i += 1
    return out

# A message is prose: several words, at least one space, and not a format spec,
# a path, an identifier list or a chunk of markup.
WORDY = re.compile(r'[a-z]{2,}\s+[a-z]{2,}', re.I)
# Code that reached the harvest by accident. A JS regex literal contains quotes,
# so the literal reader walks straight into the surrounding source and glues two
# unrelated strings together; rather than teach it JS's regex grammar — which
# needs the whole expression context to get right — reject anything that reads
# like code afterwards. Over-rejecting here costs a message; under-rejecting
# costs a false difference, and a false difference is what sends someone
# "fixing" an engine that was correct.
CODEY = re.compile(r'(return |mkStr\(|=> |\)\)|function\(|this\.[a-z]+\(|;\s*$)')
def is_message(s):
    t = s.strip()
    if len(t) < 12 or not WORDY.search(t): return False
    if t.startswith(('http', '/', '\\', 'target/', 'crates/')): return False
    if t.count('%') > 2 or t.count('<') > 2: return False
    if CODEY.search(t): return False
    return True

def norm(s):
    """Placeholders to one marker; case and trailing punctuation dropped."""
    # Rust's line continuation: a backslash at the end of a line inside a string
    # literal drops the newline AND the leading whitespace of the next line, so
    # `"a \
    #    b"` is `a b`. The scanner keeps the backslash (it keeps every escape
    # pair verbatim), which made every multi-line Rust message normalise with a
    # stray `\` in it and therefore never match the same message written on one
    # line elsewhere. That is a difference in how the STRING WAS TYPED, which is
    # exactly what this file must not report.
    s = re.sub(r'\\\n\s*', ' ', s)
    s = re.sub(r'\$\{(?:[^{}]|\{[^{}]*\})*\}', '§', s)
    s = re.sub(r'\{(?:[^{}]|\{[^{}]*\})*\}', '§', s)
    for a, b in (('\\n', ' '), ('\\"', '"'), ("\\'", "'"), ('\\`', '`'), ('\\\\', '\\')):
        s = s.replace(a, b)
    return re.sub(r'\s+', ' ', s).strip().rstrip('.:;— -').lower()

def strip_test_modules(src):
    """Drop every `#[cfg(test)] mod … { … }` block.

    A test's assertion message is not a message to a user of the language, and
    this inventory exists to compare what the ENGINES say. The rule used to be
    "skip files whose name starts with test", which misses everything in this
    workspace: the tests live in the file they test, behind `#[cfg(test)]`. The
    strings that leaked through read exactly like diagnostics — `test source
    must parse` sat in the recorded baseline as a shared message — and any test
    written with a descriptive assertion failed the gate for saying so.

    Brace counting, not a parser: the attribute is always followed by a `mod`
    whose body is balanced, and a brace inside a string literal within a test
    module would have to be unbalanced to fool it.
    """
    out, i = [], 0
    while True:
        # `#[cfg(all(test, unix))]` is the same block, for one platform.
        m = re.compile(r'#\[cfg\((?:all\()?test\b').search(src, i)
        if not m:
            out.append(src[i:])
            return ''.join(out)
        j = m.start()
        out.append(src[i:j])
        k = src.find('{', j)
        if k < 0:
            return ''.join(out)
        depth, k = 0, k
        while k < len(src):
            if src[k] == '{': depth += 1
            elif src[k] == '}':
                depth -= 1
                if depth == 0:
                    k += 1
                    break
            k += 1
        i = k

# What a Rust string is the argument OF can say it is not a message at all.
#
#   TokenKind::Error("…")  the payload of an error token. The parser drops the
#                          diagnostic it would build from one as a cascade of the
#                          lexer's own (zymbol-parser/src/lib.rs, the filter at
#                          the end of `parse`), and `run` never parses a file
#                          the lexer refused: the payload is never shown. The
#                          parser says it in so many words — the mechanism
#                          "keeps this out of the message inventory" — and this
#                          inventory had not been told.
#   unreachable!/panic!/.expect
#                          an engine's own invariant: the text of a crash, not a
#                          diagnostic any program can provoke.
#
# Measured 2026-10-02: they sat in the baseline as one-sided messages on the
# shared surface (`unterminated string`, `parse_bash_exec_expr called on
# non-BashOpen token`), and in reach.py as diagnostics nothing provokes — which
# nothing ever will.
NOT_A_MESSAGE = re.compile(r'(?:TokenKind::Error\(\s*(?:format!\(\s*)?'
                           r'|unreachable!\(\s*|panic!\(\s*|\.expect\(\s*)$')

# The same for the browser: what a program can provoke is a ZyError or a
# ZyRuntimeError. A bare `new Error("…")` is the engine's own invariant.
NOT_A_MESSAGE_JS = re.compile(r'(?<![A-Za-z])new Error\(\s*$')

def harvest(paths, quotes):
    out = {}
    for p in paths:
        src = io.open(p, encoding='utf-8', errors='replace').read()
        rust = p.endswith('.rs')
        if rust:
            src = strip_test_modules(src)
        for t, at in literals_at(src, quotes):
            if (NOT_A_MESSAGE if rust else NOT_A_MESSAGE_JS).search(src[max(0, at - 64):at]):
                continue
            if is_message(t):
                # EVERY file the message appears in, not just the first one
                # walked. A message defined in two crates used to be filed under
                # whichever `os.walk` reached first, and that order is the
                # filesystem's, not this program's: the same tree classified
                # eight messages one way on a workstation and another way on a
                # CI runner, so the gate disagreed with itself across machines.
                # A message is not "in a crate"; it is in all of them.
                out.setdefault(norm(t), (t, []))[1].append(p)
    return out

def rust_files(root):
    # Sorted, so that two machines walk the same tree in the same order. It no
    # longer decides anything — see harvest — but a listing that reorders itself
    # per filesystem is a bad foundation for anything downstream.
    for d, ds, fs in sorted(os.walk(root)):
        ds.sort()
        if '/target/' in d: continue
        # An integration-test directory is not engine code. Its assertions
        # are strings a test compares against, and a string that looks like a
        # diagnostic — `undefined variable '_inner'` — was harvested as if an
        # engine emitted it. `#[cfg(test)]` modules were already stripped (see
        # strip_test_modules); a whole `tests/` directory was not, because the
        # only filter was a file name starting with `test`, and
        # `underscore_semantics.rs` does not (found while closing GLB-039).
        if '/tests/' in (d.replace(os.sep, '/') + '/'): continue
        for fn in sorted(fs):
            if fn.endswith('.rs') and not fn.startswith('test'):
                yield os.path.join(d, fn)

# Paths are resolved from the WORKSPACE ROOT, computed from this file rather
# than from the caller's cwd. It used to read 'interpreter/crates' literally,
# so the script only ran from one directory and died everywhere else — which is
# how a tool that measures 1183 differences went unrun long enough to rot.
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BASELINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'baseline.txt')

def read_baseline():
    """The recorded set, as `side\tkey` lines. Missing file → None."""
    if not os.path.exists(BASELINE):
        return None
    out = set()
    for line in io.open(BASELINE, encoding='utf-8'):
        line = line.rstrip('\n')
        if line and not line.startswith('#'):
            out.add(line)
    return out

def write_baseline(rows):
    with io.open(BASELINE, 'w', encoding='utf-8') as f:
        f.write('# Every message one engine defines and the other does not.\n')
        f.write('# Recorded so the number can only go DOWN: a new one-sided message on\n')
        f.write('# the shared surface fails the gate, and so does an entry here that is\n')
        f.write('# no longer one-sided — remove those with --prune, which only removes.\n')
        f.write('# Regenerate deliberately:  python3 zyquality/messages/extract.py --baseline\n')
        for r in sorted(rows):
            f.write(r + '\n')

def zyjs_files():
    """zymbol.js and the modules it imports: the engine is all of them.

    It was one file until v0.0.12 moved the cursor's messages (D-16) into
    `screen.js`, shared with the browser's VM; reading zymbol.js alone made
    them look one-sided, as if zyjs said nothing when the program erred.
    """
    base = os.path.join(ROOT, 'web', 'src', 'zymbol')
    main_js = os.path.join(base, 'zymbol.js')
    files = [main_js]
    src = io.open(main_js, encoding='utf-8').read()
    for rel in re.findall(r"^import\s[^;]*?from\s+'(\./[^']+\.js)'", src, re.M):
        path = os.path.normpath(os.path.join(base, rel))
        # A generated table (casemap.js, D-18) holds data in its strings, not
        # messages: the encoded case mappings would read as four new ones.
        head = io.open(path, encoding='utf-8').read(400)
        if 'GENERATED by' not in head:
            files.append(path)
    return files

def main():
    R = harvest(rust_files(os.path.join(ROOT, 'interpreter', 'crates')), '"')
    J = harvest(zyjs_files(), '"\'`')
    same, only_r, only_j = sorted(set(R) & set(J)), sorted(set(R) - set(J)), sorted(set(J) - set(R))
    print('  Rust  %4d · zyjs %4d' % (len(R), len(J)))
    print('  coinciden %4d · sólo Rust %4d · sólo zyjs %4d' % (len(same), len(only_r), len(only_j)))

    # The split that makes the number mean something. Rust implements surfaces
    # zyjs does not have at all — the CLI, the REPL, the packager, the
    # formatter, the LSP, the compiler, the VM — and a message from one of
    # those legitimately has no counterpart. Only the SHARED surface is a
    # divergence a user can walk into: the same program, two answers.
    SHARED = {'zymbol-lexer', 'zymbol-parser', 'zymbol-semantic',
              'zymbol-interpreter', 'zymbol-common', 'zymbol-ast',
              'zymbol-error', 'zymbol-span'}
    # A module of `std/` the browser refuses to import has no message there.
    NOT_IN_A_BROWSER = ('zymbol-common/src/proc.rs', 'zymbol-common/src/web.rs',
                        'zymbol-common/src/web/server.rs')
    def crate_of(path):
        if path.endswith(NOT_IN_A_BROWSER):
            return path
        return path.split('crates/')[1].split('/')[0] if 'crates/' in path else path
    rows = set()
    n_shared = 0
    for k in only_r:
        # ANY shared crate puts the message on the shared surface, even when it
        # also lives in one zyjs has no counterpart for. The question is whether
        # a user can walk into it, and one reachable definition is enough.
        shared = any(crate_of(p) in SHARED for p in R[k][1])
        n_shared += shared
        rows.add('%s\t%s\t%s' % ('rust', 'shared' if shared else 'rust-only', k))
    for k in only_j:
        rows.add('%s\t%s\t%s' % ('zyjs', 'shared', k))
    print('  superficie compartida %4d  ·  sólo de Rust %4d  ·  sólo zyjs %4d'
          % (n_shared, len(only_r) - n_shared, len(only_j)))

    if '--baseline' in sys.argv:
        write_baseline(rows)
        print('  línea base escrita: %d mensajes de un solo lado' % len(rows))
        return 0

    if '--only-js' in sys.argv:
        print('\n── sólo en zyjs ──')
        for k in only_j: print("   ", J[k][0].replace('\\n', ' ⏎ ')[:104])
    if '--only-rust' in sys.argv:
        print('\n── sólo en Rust ──')
        for k in only_r: print('   ', R[k][0].replace('\\n', ' ⏎ ')[:104])
    if '--same' in sys.argv:
        print('\n── coinciden ──')
        for k in same: print('   ', k[:104])

    base = read_baseline()
    if base is None:
        print('  ✗ sin línea base — grábala: python3 zyquality/messages/extract.py --baseline')
        return 2

    nuevas   = sorted(rows - base)
    cerradas = sorted(base - rows)

    # `--prune` removes what is no longer one-sided, and only that. It cannot
    # add anything, so it cannot absorb a new divergence — which is why it can
    # be run without the review a full `--baseline` needs.
    if '--prune' in sys.argv:
        write_baseline(base - set(cerradas))
        print('  línea base podada: %d entrada(s) cerrada(s) quitada(s), %d quedan'
              % (len(cerradas), len(base) - len(cerradas)))
        return 0

    # An entry that is no longer one-sided is an open door on the shared
    # surface: while it is listed, that message can split again and be
    # accepted in silence. Red since 2026-10-02, the rule ZyDDT's STALE WORDING
    # follows (GLB-040). It used to be reported as an improvement, and 437
    # dead entries — 49% of the file — accumulated before anybody pruned.
    muertas = [r for r in cerradas if r.split('\t', 2)[1] == 'shared']
    if cerradas:
        print('  ↑ %d cerrada(s)%s' % (len(cerradas),
              '' if muertas else ' — fuera de la superficie compartida; --prune las quita'))
        for r in cerradas[:8]:
            side, scope, key = r.split('\t', 2)
            print('      %-4s %-9s %s' % (side, scope, key[:78]))
        if len(cerradas) > 8:
            print('      … y %d más' % (len(cerradas) - 8))
    # Only the shared surface fails the gate. A new message in the packager or
    # the REPL is not a divergence — zyjs has no packager.
    graves = [r for r in nuevas if r.split('\t', 2)[1] == 'shared']
    otras  = [r for r in nuevas if r.split('\t', 2)[1] != 'shared']
    if otras:
        print('  · %d mensaje(s) nuevos en superficie que zyjs no implementa (no es divergencia)'
              % len(otras))
    if graves:
        print('  ✗ %d mensaje(s) NUEVOS en la superficie compartida:' % len(graves))
        for r in graves:
            side, scope, key = r.split('\t', 2)
            print('      %-4s %s' % (side, key[:88]))
        return 1
    if muertas:
        print('  ✗ %d entrada(s) de la superficie compartida ya no son de un solo lado: '
              'quítalas con --prune' % len(muertas))
        return 1
    base_shared = len([r for r in base if r.split('\t', 2)[1] == 'shared'])
    print('  ✓ nada nuevo en la superficie compartida (línea base: %d de %d)'
          % (base_shared, len(base)))
    return 0

if __name__ == '__main__':
    sys.exit(main())
