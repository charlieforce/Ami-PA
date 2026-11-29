"""The pipeline model, tested against Charlie's REAL applications.

The point of using his actual pipeline rather than invented cases: a status
set that cannot represent what he already has in flight is a status set he
will fight with every week. One of these is blocked on a document, one was
deliberately skipped, one is in the third phase of a multi-stage competition,
and one has been waiting on a decision that was due in July.
"""
import sys
from datetime import date
sys.path.insert(0, '/home/claude')
import grants as g

TODAY = date(2026, 11, 29)
fails = []


def check(label, got, want):
    ok = got == want
    print("%-66s %s" % (label, "ok" if ok else "FAIL got=%r want=%r" % (got, want)))
    if not ok:
        fails.append(label)


def truthy(label, got):
    ok = bool(got)
    print("%-66s %s" % (label, "ok" if ok else "FAIL got=%r" % (got,)))
    if not ok:
        fails.append(label)


APPS = [
    {'id': 1, 'opportunity_id': 101, 'title': 'FID Impact Evaluation Grant',
     'status': g.ST_DECLINED, 'feedback': None},
    {'id': 2, 'opportunity_id': 102, 'title': 'DRK Foundation (reapplication)',
     'status': g.ST_PREPARING, 'deadline': '2026-12-10'},
    {'id': 3, 'opportunity_id': 103, 'title': 'LINGUA Africa',
     'status': g.ST_SUBMITTED, 'submitted_on': '2026-05-15',
     'decision_due': '2026-07-31', 'amount_text': '$250K cash + $400K compute'},
    {'id': 4, 'opportunity_id': 104, 'title': 'AWS Imagine Grant',
     'status': g.ST_SUBMITTED, 'amount_text': 'up to $200K + $100K credits'},
    {'id': 5, 'opportunity_id': 105, 'title': 'D-Prize Global Competition',
     'status': g.ST_SUBMITTED},
    {'id': 6, 'opportunity_id': 106, 'title': 'SheConnects Round 2',
     'status': g.ST_SKIPPED, 'skip_reason': 'structural mismatch'},
    {'id': 7, 'opportunity_id': 107, 'title': 'Accelerate Africa',
     'status': g.ST_WATCHING, 'deadline': '2026-12-08'},
    {'id': 8, 'opportunity_id': 108,
     'title': 'Bochnowski Family Veteran Fellowship',
     'status': g.ST_BLOCKED, 'blocked_on': 'locating the DD214'},
    {'id': 9, 'opportunity_id': 109, 'title': 'Acumen West Africa Fellowship',
     'status': g.ST_WATCHING, 'deadline': '2027-09-01'},
    {'id': 10, 'opportunity_id': 110, 'title': 'IEEE CTU Challenge 2026',
     'status': g.ST_SHORTLISTED, 'stage': 'Phase 3',
     'decision_due': '2026-12-05'},
]

# A synthetic won entry, to exercise the obligations path. IEEE CTU's real
# commitments if GII wins are the model for it.
WON = {'id': 11, 'opportunity_id': 111, 'title': 'Example won award',
       'status': g.ST_WON,
       'obligations': [{'what': 'present at the Winners Summit', 'due': '2026-12-12'},
                       {'what': 'submit a video presentation', 'due': '2027-06-01'}]}

print("=" * 88)
print("1. CAN THE MODEL HOLD HIS REAL PIPELINE?")
print("=" * 88)
s = g.pipeline_summary(APPS, TODAY)
print("  counts: %s" % s['counts'])
check("ten applications, all with a representable status", len(APPS), 10)
check("eight are open", s['open'], 8)
check("four are waiting on a decision", s['submitted'], 4)
check("one declined", s['declined'], 1)
truthy("every status is a known constant",
       all(a['status'] in g.OPEN_STATUSES + g.CLOSED_STATUSES for a in APPS))

print()
print("=" * 88)
print("2. WHAT A PARTNER WOULD RAISE, UNPROMPTED")
print("=" * 88)
ns = g.pipeline_nudges(APPS + [WON], TODAY)
for n in ns:
    print("  [%d] %-18s %s" % (n['urgency'], n['kind'], n['line']))
kinds = [n['kind'] for n in ns]

print()
truthy("LINGUA's July decision is flagged as overdue", 'chase' in kinds)
truthy("  and it says how long", any('121 days ago' in n['line'] for n in ns))
truthy("Accelerate Africa closing in 9 days while only watched", 'closing' in kinds)
truthy("DRK being written with 11 days left", 'finish' in kinds)
truthy("Bochnowski still blocked on the DD214", 'blocked' in kinds)
truthy("  and it names the blocker",
       any('DD214' in n['line'] for n in ns))
truthy("the won award's Winners Summit obligation is raised", 'obligation' in kinds)
truthy("submissions with no decision date are flagged, quietly",
       'no_decision_date' in kinds)
truthy("IEEE CTU's Phase 3 decision, six days out, is raised",
       'decision_soon' in kinds)
truthy("  and it names the stage", any('Phase 3' in n['line'] for n in ns))
check("Acumen, due next September, is NOT raised",
      any('Acumen' in n['line'] for n in ns), False)
check("SheConnects, skipped on purpose, is NEVER raised",
      any('SheConnects' in n['line'] for n in ns), False)
check("the skipped and closed ones are suppressed from discovery",
      g.suppress_ids(APPS + [WON]), {101, 106, 111})

print()
print("=" * 88)
print("3. URGENCY ORDER - the chase and the closing deadline come first")
print("=" * 88)
check("most urgent item is urgency 1", ns[0]['urgency'], 1)
truthy("urgency never decreases down the list",
       all(ns[i]['urgency'] <= ns[i + 1]['urgency'] for i in range(len(ns) - 1)))

print()
print("=" * 88)
print("4. THE PIPELINE SECTION OF THE SUNDAY BRIEF")
print("=" * 88)
sec = g.pipeline_section(APPS + [WON], TODAY)
print()
print(sec)
print()
truthy("it leads with the counts", 'YOUR APPLICATIONS' in sec)
truthy("it is capped so it stays readable", len(sec.split('\n')) <= 10)
truthy("it tells her not to invent a status", 'Never invent a status' in sec)

print()
print("--- a quiet pipeline week ---")
calm = g.pipeline_section([{'id': 1, 'title': 'X', 'status': g.ST_WATCHING,
                            'deadline': '2027-06-01'}], TODAY)
print(calm)
truthy("says nothing needs chasing", 'Nothing needs chasing' in calm)

print()
print("=" * 88)
print("5. ADDING A COUNTRY - no code change")
print("=" * 88)
ng = g.country_scope('Nigeria', ['Lagos', 'Abuja'])
custom = [ng] + [{'label': l, 'kind': k, 'cues': dict(g._SCOPE_CUES).get(l, [])}
                 for l, k in g.SCOPES]
check("a Lagos listing resolves to the new label",
      g.infer_scopes('Fund for NGOs in Lagos', scopes=custom), ['for Nigeria'])
check("Sierra Leone still resolves with the extended list",
      g.infer_scopes('Schools in Freetown', scopes=custom),
      [g.SCOPE_SIERRA_LEONE])
prof = {'audience': g.AUD_GII_US,
        'facts': {'countries': ['Nigeria', 'Kenya'], 'legal_form': 'US 501(c)(3)'}}
o = {'id': 1, 'title': 'Lagos education organisations fund',
     'description': 'For registered NGOs in Lagos', 'deadline': '2027-02-01'}
o['scopes'] = g.infer_scopes(o['title'], o['description'], scopes=custom)
m = g.match(o, prof, TODAY)
truthy("and it matches once Nigeria is in his profile", m)
truthy("  naming the country in the why",
       m and any('Nigeria' in w for w in m['why']))
noprof = {'audience': g.AUD_GII_US,
          'facts': {'countries': ['Kenya'], 'legal_form': 'US 501(c)(3)'}}
check("but NOT if Nigeria is not a country he works in",
      g.match(o, noprof, TODAY), None)

print()
print("=" * 88)
if fails:
    print("%d FAILURE(S)" % len(fails))
    for f in fails:
        print("  - " + f)
    sys.exit(1)
print("ALL CHECKS PASSED")
