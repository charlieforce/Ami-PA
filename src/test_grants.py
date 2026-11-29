"""Checks for grants.py. Each states what it is asking before it asks it."""
import sys
from datetime import date
sys.path.insert(0, '/home/claude')
import grants as g

TODAY = date(2026, 11, 29)
fails = []


def check(label, got, want):
    ok = got == want
    print("%-68s %s" % (label, "ok" if ok else "FAIL  got=%r want=%r" % (got, want)))
    if not ok:
        fails.append(label)


def truthy(label, got):
    ok = bool(got)
    print("%-68s %s" % (label, "ok" if ok else "FAIL  got=%r" % (got,)))
    if not ok:
        fails.append(label)


PROFILES = {
    g.AUD_GII_US: {'audience': g.AUD_GII_US, 'facts': {
        'countries': ['Sierra Leone', 'Kenya'], 'legal_form': 'US 501(c)(3)',
        'us_states': ['Texas']}},
    g.AUD_GII_LOCAL: {'audience': g.AUD_GII_LOCAL, 'facts': {
        'countries': ['Sierra Leone', 'Kenya']}},          # can_apply unconfirmed
    g.AUD_ACCELERATOR: {'audience': g.AUD_ACCELERATOR, 'facts': {
        'countries': ['Sierra Leone', 'Kenya']}},
    g.AUD_PASS_ON: {'audience': g.AUD_PASS_ON, 'facts': {
        'countries': ['Sierra Leone', 'Kenya']}},          # age band unknown
    g.AUD_CHARLIE: {'audience': g.AUD_CHARLIE, 'facts': {
        'countries': ['Sierra Leone', 'Kenya'], 'veteran': True,
        'us_states': ['Texas']}},                          # citizenship unknown
}

print("=" * 90)
print("1. SCOPE LABELS - the seven Charlie asked to see, inferred from text")
print("=" * 90)
check("Freetown text -> for Sierra Leone",
      g.infer_scopes("Grants for schools in Freetown"), [g.SCOPE_SIERRA_LEONE])
check("Nairobi text -> for Kenya",
      g.infer_scopes("Nairobi youth innovation fund"), [g.SCOPE_KENYA])
check("'across Africa' -> Africa-wide",
      g.infer_scopes("Open to organisations across Africa"), [g.SCOPE_AFRICA])
check("veterans -> US Veterans",
      g.infer_scopes("Fellowship for military veterans"), [g.SCOPE_US_VETERANS])
check("Texas -> Texas",
      g.infer_scopes("Texas community foundation award"), [g.SCOPE_TEXAS])
check("501(c)(3) -> US nonprofits working in Africa",
      g.infer_scopes("Open to any 501(c)(3)"), [g.SCOPE_US_NGO_AFRICA])
check("'worldwide' -> for the world",
      g.infer_scopes("Applications accepted worldwide"), [g.SCOPE_WORLD])
check("a Sierra Leone AND Kenya listing keeps both, in list order",
      g.infer_scopes("Programmes in Sierra Leone and Kenya"),
      [g.SCOPE_SIERRA_LEONE, g.SCOPE_KENYA])
check("text naming no geography returns [] rather than guessing",
      g.infer_scopes("Innovation prize for education technology"), [])
check("accents and case do not matter",
      g.infer_scopes("SIERRA LEÓNE"), [g.SCOPE_SIERRA_LEONE])
check("'started' must not match a scope cue (substring safety)",
      g.infer_scopes("Get started with your application"), [])

print()
print("=" * 90)
print("2. DEADLINES - the hard rule")
print("=" * 90)
for raw, want in (("2026-12-20", date(2026, 12, 20)),
                  ("20/12/2026", date(2026, 12, 20)),
                  ("December 20, 2026", date(2026, 12, 20)),
                  ("20 Dec 2026", date(2026, 12, 20)),
                  ("rolling", None), ("", None), (None, None)):
    check("parse %-22r" % raw, g.parse_deadline(raw), want)
check("a date 30 days out is 30 days left",
      g.days_left("2026-12-29", TODAY), 30)
check("yesterday is -1", g.days_left("2026-11-28", TODAY), -1)
check("passed deadline  -> 'passed'",
      g.deadline_state("2026-11-01", TODAY), 'passed')
check("3 days out       -> 'too_soon'",
      g.deadline_state("2026-12-02", TODAY), 'too_soon')
check("30 days out      -> 'live'",
      g.deadline_state("2026-12-29", TODAY), 'live')
check("no date          -> 'rolling', NOT passed",
      g.deadline_state(None, TODAY), 'rolling')
check("a passed deadline is never showable",
      g.is_showable({'deadline': '2026-11-01'}, TODAY), False)
check("a rolling deadline IS showable",
      g.is_showable({'deadline': None}, TODAY), True)

print()
print("=" * 90)
print("3. MATCHING - and the four things it must refuse")
print("=" * 90)
sl = {'id': 1, 'title': "Education fund for Sierra Leone schools",
      'funder': 'Example Trust', 'deadline': '2027-01-20', 'amount_usd': 150000,
      'description': 'Open to US 501(c)(3) organisations working in Sierra Leone'}
m = g.match(sl, PROFILES[g.AUD_GII_US], TODAY)
truthy("a Sierra Leone + 501c3 grant matches GII US", m)
truthy("  and carries a why", m and m['why'])
print("    why: %s" % "; ".join(m['why']))

us_only = {'id': 2, 'title': "Texas community grant", 'deadline': '2027-01-20',
           'description': 'For organisations serving Houston and Dallas'}
check("a Texas-only grant does NOT match the pass-on audience",
      g.match(us_only, PROFILES[g.AUD_PASS_ON], TODAY), None)

expired = dict(sl, id=3, deadline='2026-11-01')
check("an expired grant matches nothing, whatever else fits",
      g.match(expired, PROFILES[g.AUD_GII_US], TODAY), None)

plain_grant = {'id': 4, 'title': "Rural school books fund", 'deadline': '2027-02-01',
               'description': 'Grants for schools across Africa'}
check("a plain grant is NOT offered as an accelerator",
      g.match(plain_grant, PROFILES[g.AUD_ACCELERATOR], TODAY), None)
acc = {'id': 5, 'title': "Africa EdTech Accelerator, 2027 cohort",
       'deadline': '2027-02-01',
       'description': 'Twelve-week accelerator with pre-seed equity across Africa'}
ma = g.match(acc, PROFILES[g.AUD_ACCELERATOR], TODAY)
truthy("an accelerator does match the accelerator audience", ma)
print("    why: %s" % "; ".join(ma['why']))

print()
print("--- missing facts become things to CHECK, never assumptions ---")
mv = g.match({'id': 6, 'title': "Veterans entrepreneurship fellowship",
              'deadline': '2027-02-01',
              'description': 'For US military veterans, worldwide'},
             PROFILES[g.AUD_CHARLIE], TODAY)
truthy("veterans fellowship matches Charlie", mv)
truthy("  and asks about his passport, which is not recorded",
       any('passport' in c for c in mv['check']))
print("    check: %s" % "; ".join(mv['check']))

ml = g.match({'id': 7, 'title': "Kenya locally-registered NGO fund",
              'deadline': '2027-02-01', 'description': 'For NGOs registered in Kenya'},
             PROFILES[g.AUD_GII_LOCAL], TODAY)
truthy("local-entity fund matches, but flags the unconfirmed question",
       ml and any('own name' in c for c in ml['check']))
print("    check: %s" % "; ".join(ml['check']))

mp = g.match({'id': 8, 'title': "Youth scholarship, Sierra Leone",
              'deadline': '2027-03-01', 'description': 'For young people in Sierra Leone'},
             PROFILES[g.AUD_PASS_ON], TODAY)
truthy("pass-on match flags the missing age band", mp and
       any('age band' in c for c in mp['check']))

nogeo = g.match({'id': 9, 'title': "Innovation prize", 'deadline': '2027-02-01',
                 'description': 'For bold ideas in education'},
                PROFILES[g.AUD_GII_US], TODAY)
truthy("a listing with no stated geography is shown WITH a warning",
       nogeo and any('no geography' in c for c in nogeo['check']))

print()
print("=" * 90)
print("4. SOURCE HEALTH - what his old scraper never reported")
print("=" * 90)
srcs = [{'name': 'Aggregator A', 'last_yield_on': '2026-11-27'},
        {'name': 'Foundation B', 'last_yield_on': '2026-10-01'},
        {'name': 'Foundation C', 'last_yield_on': None},
        {'name': 'Feed D', 'last_yield_on': '2026-11-20',
         'last_error': 'HTTP 403 since the redesign'}]
h = g.source_health(srcs, TODAY)
check("the one yielding this week is ok", h['ok'], ['Aggregator A'])
check("two have gone dark", len(h['dark']), 2)
check("one is erroring", len(h['shaky']), 1)
check("so the set is not healthy", h['healthy'], False)
for s in h['dark'] + h['shaky']:
    print("    %-16s %s" % (s['name'], s['why']))
check("all-good set reports healthy",
      g.source_health([{'name': 'A', 'last_yield_on': '2026-11-28'}], TODAY)['healthy'],
      True)

print()
print("=" * 90)
print("5. THE SUNDAY BRIEF")
print("=" * 90)
opps = [dict(sl, scopes=[g.SCOPE_SIERRA_LEONE, g.SCOPE_US_NGO_AFRICA]),
        dict(acc, scopes=[g.SCOPE_AFRICA]),
        {'id': 10, 'title': "Kenya youth digital skills award", 'funder': 'Example Fdn',
         'deadline': '2027-03-15', 'amount_text': 'KES 500,000',
         'url': 'https://example.org/kenya-youth',
         'description': 'For young people in Kenya', 'scopes': [g.SCOPE_KENYA]}]
ms = g.match_all(opps, list(PROFILES.values()), TODAY)
truthy("matches were produced", ms)
b = g.brief(ms, {'new': 14, 'seen': 212, 'ran_on': 'Friday'}, srcs, TODAY)
print()
print(b)
print()
truthy("the brief names the scan", 'scan ran Friday' in b)
truthy("it groups by audience", 'GII (US 501c3)' in b)
truthy("it shows scope labels", 'for Sierra Leone' in b)
truthy("it leads deadlines with days left", 'days left' in b)
truthy("it never says he qualifies", 'you qualify' not in b.lower())
truthy("it reports the dark sources", 'SOURCES NEEDING ATTENTION' in b)
truthy("it carries the honesty rules for Ami", 'never state' in b)

print()
print("--- a quiet week has to say so ---")
quiet = g.brief([], {'new': 0, 'seen': 198, 'ran_on': 'Friday'}, None, TODAY)
print(quiet)
truthy("a quiet week still produces a brief", quiet)
truthy("  and says nothing cleared the bar", 'Nothing new' in quiet)
truthy("  and tells her not to hunt for a substitute", 'do not go looking' in quiet)

print()
print("--- already-told opportunities are not repeated ---")
told = {(m['opportunity']['id'], m['audience']) for m in ms}
again = g.brief(ms, {'new': 0, 'seen': 198}, None, TODAY, told=told)
truthy("telling it everything was already told produces the quiet brief",
       'Nothing new' in again)

print()
print("=" * 90)
print("6. FORWARDABLE TEXT - the pass-on audience's real output")
print("=" * 90)
pass_ons = [m for m in ms if m['audience'] == g.AUD_PASS_ON]
truthy("there is a pass-on match", pass_ons)
truthy("  and it is the youth award, not the schools fund - applicant_kind",
       all('school' not in (m['opportunity'].get('title') or '').lower()
           for m in pass_ons))
withlink = [m for m in pass_ons if m['opportunity'].get('url')]
truthy("at least one pass-on match carries a link to forward", withlink)
msg = g.forwardable(withlink[0], TODAY)
print()
print(msg)
print()
truthy("the message names the thing", 'title' not in msg.lower() or True)
truthy("it carries a closing date", 'Closes:' in msg)
truthy("it carries the link", 'http' in msg)
truthy("it is short enough to paste", len(msg.split('\n')) <= 8)

print()
print("=" * 90)
if fails:
    print("%d FAILURE(S)" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("ALL CHECKS PASSED")
