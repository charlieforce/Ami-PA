"""Guard checks for app.py. Reads the source; never imports it.

This file has been on the deploy checklist for a month and was never written,
and the reason was real: the guards live inside app.py, and importing app.py
boots Flask and starts the scheduler. So this suite PARSES the source instead
of importing it - the technique that found two live bugs on 29 November.

It is a RATCHET, not a cliff. Known debts are recorded with the count they
are at today and the test fails only if the count GROWS. Bug classes that
should never recur are asserted at zero. That way the suite is useful on the
day it is written rather than after a cleanup that may never happen.

Run from src/:   python3 test_guards.py
"""
import ast
import io
import os
import re
import sys
import tokenize

APP = 'app.py'
PROCFILE = '../Procfile'
BRIEFTAB = 'frontend/src/pages/BriefingTab.jsx'
FITTAB = 'frontend/src/components/FitnessTab.jsx'

# Debts as they stand on 29 November 2026. Lower these when you fix them;
# the suite fails if they rise.
RATCHET = {
    'priority_desc': 7,       # text-column ordering: medium > low > high
    'self_assign': 1,         # brainstorm_ideas = brainstorm_ideas
    'duplicate_defs': 5,      # module-level names defined twice;
                              # the docs said 8, which counted nested
                              # defs that cannot shadow anything
}

fails, notes = [], []


def ok(label):
    print("%-70s ok" % label)


def bad(label, detail=''):
    print("%-70s FAIL %s" % (label, detail))
    fails.append("%s %s" % (label, detail))


def check(label, got, want):
    if got == want:
        ok(label)
    else:
        bad(label, "got=%r want=%r" % (got, want))


def ratchet(label, key, got):
    want = RATCHET[key]
    if got > want:
        bad(label, "rose from %d to %d" % (want, got))
    elif got < want:
        print("%-70s ok   (improved: %d, was %d - lower the ratchet)"
              % (label, got, want))
        notes.append("%s is now %d, was %d - update RATCHET" % (key, got, want))
    else:
        print("%-70s ok   (%d, unchanged)" % (label, got))


if not os.path.exists(APP):
    sys.exit("run this from src/ - %s not found" % APP)

SRC = open(APP, encoding='utf-8').read()
TREE = ast.parse(SRC)
LINES = SRC.split('\n')


def string_tokens():
    for tok in tokenize.generate_tokens(io.StringIO(SRC).readline):
        if tok.type == tokenize.STRING:
            yield tok


def literal(name):
    """The source text of a module-or-function-level assignment to `name`."""
    m = re.search(r'(?m)^\s*%s\s*=\s*(.+?)(?=\n\s*(?:\w+\s*=|def |class |@|\Z))'
                  % re.escape(name), SRC, re.S)
    return m.group(1) if m else None


print("=" * 92)
print("1. THINGS THAT MUST NOT CHANGE")
print("=" * 92)

pw = 'AMI_PASSWORD = os.getenv("AMI_PASSWORD", "charlie")'
check("the password definition is byte-identical", SRC.count(pw), 1)
guard = ('if os.getenv("AMI_ENV") == "production" and AMI_PASSWORD == "charlie":')
if guard in SRC and SRC.index(guard) > SRC.index(pw):
    ok("the production guard follows it, in that order")
else:
    bad("the production guard follows it, in that order")

if os.path.exists(PROCFILE):
    proc = open(PROCFILE).read()
    check("Procfile still has --workers 1 (the scheduler is in-process)",
          '--workers 1' in proc, True)
else:
    bad("Procfile found")

check("send_evening_closeout still opts out of conversation logging",
      'log_to_conversations=False' in SRC, True)

# the week review's guard must be spent only after the write succeeds
wr = re.search(r"_week_review\(\).*?print\(\"sunday review sent\"\)", SRC, re.S)
if wr:
    blk = wr.group(0)
    i_ins, i_said = blk.find('INSERT INTO conversations'), blk.find("_nudge_said('weekreview')")
    if i_ins >= 0 and i_said > i_ins:
        ok("_nudge_said('weekreview') comes AFTER its insert")
    else:
        bad("_nudge_said('weekreview') comes AFTER its insert",
            "insert at %d, nudge_said at %d" % (i_ins, i_said))
else:
    bad("found the sunday_review block")

print()
print("=" * 92)
print("2. BUG CLASSES THAT MUST STAY AT ZERO")
print("=" * 92)

# a raw string holding a literal backslash-b matches nothing, ever. Two of
# these shipped and ran for weeks always returning None.
doubled = [(t.start[0], t.string[:60]) for t in string_tokens()
           if t.string[:2].lower().startswith('r') and '\\\\b' in t.string]
check("no raw string contains a doubled backslash-b", len(doubled), 0)
for ln, s in doubled:
    print("      line %d: %s" % (ln, s))

# line 24545 once held two literal backspace bytes where \b was meant, and
# the terminal drew them by rubbing out the preceding character
ctrl = [(i + 1, repr(l)) for i, l in enumerate(LINES)
        if any(ord(c) < 9 or ord(c) in (11, 12) for c in l)]
check("no literal control characters in the source", len(ctrl), 0)
for ln, s in ctrl[:5]:
    print("      line %d: %s" % (ln, s[:70]))

# every regex literal must compile. re.compile at module level is valid
# Python that only fails when it runs, so py_compile does not catch it.
# Only strings actually PASSED to re.* count. The first version of this
# check asked "does this string look like a regex" and flagged 545 failures -
# every parameterised SQL statement in the file, because VALUES (?, ?)
# contains "(?" and "(?," is not a valid regex extension. A heuristic cannot
# tell a pattern from a query; the parse can.
uncompilable = []
_RE_FUNCS = {'search', 'match', 'fullmatch', 'compile', 'sub', 'subn',
             'split', 'findall', 'finditer'}
for node in ast.walk(TREE):
    if not isinstance(node, ast.Call) or not node.args:
        continue
    f = node.func
    name = f.attr if isinstance(f, ast.Attribute) else getattr(f, 'id', None)
    if name not in _RE_FUNCS:
        continue
    # re.sub's pattern is still the first argument; str.split is not re.split,
    # so require the call to be an attribute of something named like re
    if isinstance(f, ast.Attribute):
        base = getattr(f.value, 'id', '')
        if not (base == 're' or base.startswith('_r')):
            continue
    arg = node.args[0]
    if not isinstance(arg, ast.Constant) or not isinstance(arg.value, str):
        continue
    try:
        re.compile(arg.value)
    except re.error as e:
        uncompilable.append((node.lineno, arg.value[:50], str(e)))
check("every pattern passed to re.* compiles", len(uncompilable), 0)
for ln, v, e in uncompilable[:6]:
    print("      line %d: %r -> %s" % (ln, v, e))

print()
print("=" * 92)
print("3. GUARDS THAT HAVE ACTUALLY FAILED BEFORE")
print("=" * 92)

# "whose birthday is today?" filed a person called `whose`, twice, six weeks
# apart. _BD_NOTNAME is what stops it.
bd = literal('_BD_NOTNAME')
if bd:
    words = set(re.findall(r"'([a-z]+)'", bd))
    missing = {'whose', 'who', 'whom', 'whoever', 'anyone', 'anybody'} - words
    check("_BD_NOTNAME still rejects the interrogatives", missing, set())
else:
    bad("_BD_NOTNAME found")

# `a lan` with no word boundary matched inside "a land", and he talks about
# land constantly. Fixed 29 November, in a feature that had never run.
m = re.search(r'looks_like_lesson = bool\(_re\.search\(\s*(r"[^"]+")', SRC)
if m:
    pat = ast.literal_eval(m.group(1))
    land = [s for s in ("i bought a land in bo", "we need a land survey",
                        "we fence a land for the chicken farm")
            if re.search(pat, s)]
    check("the lesson trigger ignores 'a land' sentences", land, [])
    real = [s for s in ("lesson learned pan di house: check the sand",
                        "wetin wi lan pan di bo farm?",
                        "what lessons do we have?")
            if re.search(pat, s)]
    check("  and still catches the real phrasings", len(real), 3)
else:
    bad("found the lesson trigger")

# 'observing' matched "I was observing the team in Bo". Removed 29 November -
# and the first check for it read the word out of its own comment, so this
# one strips comments before measuring.
m = re.search(r"# Stargazing Engine.*?\]\):", SRC, re.S)
if m:
    code = "\n".join(l.split('#')[0] for l in m.group(0).split('\n'))
    kw = re.findall(r"'([^']+)'", code)
    check("the sky engine has no bare 'observing' keyword",
          'observing' in kw, False)
    hits = [w for w in kw if w in "what can i watch tonight?"]
    check("  and still catches 'what can i watch tonight?'", bool(hits), True)
    stray = [w for w in kw if w in "i was observing the team in bo"]
    check("  and ignores 'i was observing the team in bo'", stray, [])
else:
    bad("found the stargazing routing block")

print()
print("=" * 92)
print("4. KNOWN DEBTS - these may not grow")
print("=" * 92)

ratchet("ORDER BY priority DESC on a text column", 'priority_desc',
        len(re.findall(r'priority DESC', SRC)))

# ast, not a regex: `prompt=prompt` on its own line inside a multi-line call
# is a keyword argument, and a regex counted two of those as self-assignments.
selfassign = []
for node in ast.walk(TREE):
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        t, v = node.targets[0], node.value
        if isinstance(t, ast.Name) and isinstance(v, ast.Name) and t.id == v.id:
            selfassign.append((node.lineno, t.id))
ratchet("self-assignments (X = X)", 'self_assign', len(selfassign))
for ln, n in selfassign:
    print("      line %d: %s = %s" % (ln, n, n))

# a second definition further down the file silently overrides the first
seen, dups = {}, {}
for node in TREE.body:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        if node.name in seen:
            dups[node.name] = dups.get(node.name, 1) + 1
        seen[node.name] = node.lineno
ratchet("function names defined more than once", 'duplicate_defs', len(dups))
if dups:
    print("      %s" % ", ".join(sorted(dups)))

print()
print("=" * 92)
print("5. THE FRONTEND FIXES OF 29 NOVEMBER")
print("=" * 92)

if os.path.exists(BRIEFTAB):
    bt = open(BRIEFTAB, encoding='utf-8').read()
    check("BriefingTab still treats an empty stories object as no stories",
          'Object.keys(_st).some' in bt, True)
else:
    bad("BriefingTab.jsx found")

if os.path.exists(FITTAB):
    ft = open(FITTAB, encoding='utf-8').read()
    m = re.search(r'tabs: \{[^}]*\}', ft)
    style = m.group(0) if m else ''
    check("the Fitness tab row wraps rather than scrolling",
          "flexWrap: 'wrap'" in style and "overflowX" not in style, True)
else:
    bad("FitnessTab.jsx found")

print()
print("=" * 92)
if notes:
    print("NOTES")
    for n in notes:
        print("  - " + n)
    print()
if fails:
    print("%d FAILURE(S)" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("ALL GUARDS HOLD")
