"""Grant and opportunity discovery for Ami.

Pure computation. Imports nothing from app.py, so it can be tested on its own
and cannot create an import cycle. The database, the scheduler and the Sunday
brief live in app.py and call in here. Same shape as sky.py, for the same
reason: this is where the judgement lives, and judgement needs tests.

Charlie had a 139-source scraper and stopped trusting it inside a few months.
It did not break loudly - it rotted quietly, and he found out by losing
confidence. Every design choice here is aimed at that:

  * Fetching is INJECTED, never hardcoded, so every path is testable offline.
  * A source carries its own health. When one goes dark the Sunday brief says
    so, instead of the list just getting shorter.
  * Nothing is asserted as eligible. Every match carries WHY, and the words
    are "this looks like a fit, here is what to check".
  * A passed deadline is never shown. It is worse than silence.
"""

import json
import re
import unicodedata
from datetime import date, datetime, timedelta

# --------------------------------------------------------------------------
# Scopes - the labels Charlie asked to see on every opportunity
# --------------------------------------------------------------------------
# "The grants should show, 'for Kenya for Sierra Leone' 'for Africa wide'
#  'for the world' US Veterans, Texas, etc."
#
# A controlled list on purpose. Free-text scope drifts into forty spellings of
# "Sub-Saharan Africa" within a month, and then the filter he actually wants -
# show me only Sierra Leone - quietly stops working.

SCOPE_SIERRA_LEONE = "for Sierra Leone"
SCOPE_KENYA = "for Kenya"
SCOPE_AFRICA = "Africa-wide"
SCOPE_WORLD = "for the world"
SCOPE_US_NGO_AFRICA = "for US nonprofits working in Africa"
SCOPE_US_VETERANS = "US Veterans"
SCOPE_TEXAS = "Texas"
SCOPE_WEST_AFRICA = "West Africa"
SCOPE_EAST_AFRICA = "East Africa"
SCOPE_DIASPORA = "African diaspora"

SCOPES = [
    (SCOPE_SIERRA_LEONE, "country"),
    (SCOPE_KENYA, "country"),
    (SCOPE_WEST_AFRICA, "region"),
    (SCOPE_EAST_AFRICA, "region"),
    (SCOPE_AFRICA, "region"),
    (SCOPE_WORLD, "region"),
    (SCOPE_US_NGO_AFRICA, "class"),
    (SCOPE_US_VETERANS, "class"),
    (SCOPE_TEXAS, "class"),
    (SCOPE_DIASPORA, "class"),
]

# What text means which scope. Ordered: the most specific wins a tie, which is
# why Sierra Leone and Kenya sit above the regional labels.
_SCOPE_CUES = [
    (SCOPE_SIERRA_LEONE, [r"\bsierra ?leone\b", r"\bfreetown\b", r"\bsalone\b",
                          r"\bbo district\b", r"\bkenema\b"]),
    (SCOPE_KENYA, [r"\bkenya\b", r"\bkenyan\b", r"\bnairobi\b", r"\bkisumu\b",
                   r"\bkendu bay\b", r"\bkisii\b"]),
    (SCOPE_WEST_AFRICA, [r"\bwest africa\b", r"\bwest-african\b", r"\becowas\b",
                         r"\bsahel\b"]),
    (SCOPE_EAST_AFRICA, [r"\beast africa\b", r"\beast-african\b",
                         r"\beac\b", r"\bhorn of africa\b"]),
    (SCOPE_AFRICA, [r"\bafrica\b", r"\bafrican\b", r"\bsub-?saharan\b",
                    r"\bcontinent-?wide\b"]),
    (SCOPE_US_VETERANS, [r"\bveteran\b", r"\bveterans\b", r"\bmilitary service\b",
                         r"\bservice ?members?\b", r"\bex-?service\b"]),
    (SCOPE_TEXAS, [r"\btexas\b", r"\btexan\b", r"\baustin, ?tx\b",
                   r"\bhouston\b", r"\bdallas\b"]),
    (SCOPE_US_NGO_AFRICA, [r"\b501\(?c\)?\(?3\)?\b", r"\bus-?based nonprofits?\b",
                           r"\bu\.s\.-?based (?:non-?profit|ngo|organi[sz]ation)"]),
    (SCOPE_DIASPORA, [r"\bdiaspora\b"]),
    (SCOPE_WORLD, [r"\bglobal\b", r"\bworldwide\b", r"\bany country\b",
                   r"\ball countries\b", r"\binternational applicants\b"]),
]


def _norm(text):
    """Lowercase, strip accents, squash whitespace. Cheap and predictable."""
    t = unicodedata.normalize('NFKD', str(text or ''))
    t = ''.join(c for c in t if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', t.lower()).strip()


def country_scope(name, extra_cues=None):
    """A scope definition for a country Charlie adds later.

    "We should make sure the feature allows me to add a new country to the
    search for specific searches." Adding Nigeria must not need a code
    change, so a scope is DATA: a label, a kind, and the text cues that
    identify it. Callers pass the stored list into infer_scopes; the module
    constants below are only the seed.
    """
    n = (name or '').strip()
    if not n:
        return None
    cues = [r"\b%s\b" % re.escape(_norm(n))]
    # the demonym, cheaply: Kenya -> kenyan, Ghana -> ghanaian is missed, so
    # callers can pass extra_cues for cities and adjectives that matter
    cues.append(r"\b%sn?\b" % re.escape(_norm(n)))
    for c in (extra_cues or []):
        cues.append(r"\b%s\b" % re.escape(_norm(c)))
    return {'label': "for %s" % n, 'kind': 'country', 'cues': cues,
            'country': n}


def _as_defs(scopes):
    """Accept either the seed tuples or stored dicts, and normalise."""
    if not scopes:
        return [{'label': l, 'kind': k, 'cues': dict(_SCOPE_CUES).get(l, []),
                 'country': l[4:] if l.startswith('for ') and k == 'country' else None}
                for l, k in SCOPES]
    out = []
    for sc in scopes:
        if isinstance(sc, dict):
            out.append({'label': sc.get('label'), 'kind': sc.get('kind'),
                        'cues': sc.get('cues') or [],
                        'country': sc.get('country')})
        else:
            l, k = sc
            out.append({'label': l, 'kind': k,
                        'cues': dict(_SCOPE_CUES).get(l, []),
                        'country': l[4:] if l.startswith('for ') and k == 'country' else None})
    return out


def infer_scopes(*texts, **kw):
    """Which scope labels this opportunity's text supports.

    `scopes=` passes the stored definitions, so a country Charlie added last
    week is matched without touching this file. Omitted, the seed list is
    used. Order follows the list given, so output is stable and comparable.
    Returns [] when nothing matched - a real answer, not a failure, and it
    means a human has to look. Better an unlabelled row than a wrong one.
    """
    defs = _as_defs(kw.get('scopes'))
    blob = _norm(' '.join(str(t or '') for t in texts))
    if not blob:
        return []
    found = set()
    for d in defs:
        for cue in (d['cues'] or []):
            if re.search(cue, blob):
                found.add(d['label'])
                break
    # "for the world" and a named country are contradictory in practice: a
    # global programme that also says "Kenya" usually means Kenya is an
    # example, not the limit. Keep both - he can see the pair and judge - but
    # never let a bare mention of a country suppress the global label.
    return [d['label'] for d in defs if d['label'] in found]


def scope_kind(label):
    for l, k in SCOPES:
        if l == label:
            return k
    return None


# --------------------------------------------------------------------------
# Audiences - who can actually apply
# --------------------------------------------------------------------------
AUD_GII_US = "gii_us"
AUD_GII_LOCAL = "gii_local"
AUD_ACCELERATOR = "accelerator"
AUD_PASS_ON = "pass_on"
AUD_CHARLIE = "charlie"

# The three Charlie named as his focus. These lead the Sunday brief; the other
# two are stored and matched and answerable, they just do not drive a nudge.
FOCUS_AUDIENCES = [AUD_GII_US, AUD_ACCELERATOR, AUD_PASS_ON]

AUDIENCE_LABELS = {
    AUD_GII_US: "GII (US 501c3)",
    AUD_GII_LOCAL: "GII local entities",
    AUD_ACCELERATOR: "Accelerators and programmes",
    AUD_PASS_ON: "For your people in SL and Kenya",
    AUD_CHARLIE: "Training for you",
}


# --------------------------------------------------------------------------
# Who the applicant is - the single most useful classification
# --------------------------------------------------------------------------
# Almost every listing says, in words, whether it funds an organisation or a
# person. Getting this one field right is what stops a schools fund being
# offered as training for Charlie, and a student bursary being offered to a
# 501(c)(3). Without it, geography was the only thing the matcher had - and
# geography is shared by all five profiles, so everything matched everything.

_ORG_CUES = [r"\borgani[sz]ations?\b", r"\bngos?\b", r"\bnon-?profits?\b",
             r"\bcharit(?:y|ies)\b", r"\b501\(?c\)?\(?3\)?\b",
             r"\binstitutions?\b", r"\bgrantees?\b", r"\bschools?\b",
             r"\bregistered\b", r"\bcompan(?:y|ies)\b", r"\bstart-?ups?\b",
             r"\bventures?\b", r"\bteams?\b", r"\baccelerators?\b",
             r"\bincubators?\b", r"\bcohorts?\b", r"\bequity\b",
             r"\bfounders?\b", r"\bpre-?seed\b", r"\bseed round\b"]

_INDIV_CUES = [r"\bscholarships?\b", r"\bbursar(?:y|ies)\b", r"\bstudents?\b",
               r"\byoung people\b", r"\byouth\b", r"\bindividuals?\b",
               r"\bapplicants? aged\b", r"\bfellowships? for\b",
               r"\bearly-?career\b", r"\bmid-?career\b", r"\btrainees?\b",
               r"\bgraduates?\b", r"\bundergraduates?\b", r"\blearners?\b",
               r"\bveterans?\b", r"\bprofessionals?\b"]


def applicant_kind(opp):
    """'organisation', 'individual', 'either', or None when it does not say.

    None is not a failure - it means a human has to look, and the matcher
    turns it into a thing-to-check rather than a guess.
    """
    blob = _norm('%s %s' % (opp.get('title'), opp.get('description')))
    if not blob:
        return None
    org = any(re.search(c, blob) for c in _ORG_CUES)
    ind = any(re.search(c, blob) for c in _INDIV_CUES)
    if org and ind:
        return 'either'
    if org:
        return 'organisation'
    if ind:
        return 'individual'
    return None


_YOUTH_CUES = [r"\byouth\b", r"\byoung people\b", r"\bstudents?\b",
               r"\bpupils?\b", r"\bschool-?leavers?\b", r"\bteenagers?\b",
               r"\bunder ?(?:1[0-9]|2[0-9])\b", r"\baged ?1[0-9]\b",
               r"\bundergraduates?\b", r"\bscholarships?\b",
               r"\bbursar(?:y|ies)\b", r"\bfirst-?generation\b"]

_PRO_CUES = [r"\bmid-?career\b", r"\bexecutives?\b", r"\bsenior\b",
             r"\bleaders(?:hip)?\b", r"\bprofessionals?\b",
             r"\bveterans?\b", r"\bfounders?\b", r"\bmanagers?\b",
             r"\bdirectors?\b", r"\bpractitioners?\b", r"\balumni\b",
             r"\bmba\b", r"\bexperienced\b"]


def life_stage(opp):
    """'youth', 'professional', 'either' or None.

    The second discriminator, and it is needed because 'individual' alone put
    a Kenyan youth digital-skills award under "training for Charlie". He is in
    his forties and has been a senior PM at IBM and Microsoft; a school-leaver
    bursary is not his training, and an executive fellowship is not something
    his students can enter.
    """
    blob = _norm('%s %s' % (opp.get('title'), opp.get('description')))
    if not blob:
        return None
    y = any(re.search(c, blob) for c in _YOUTH_CUES)
    p = any(re.search(c, blob) for c in _PRO_CUES)
    if y and p:
        return 'either'
    if y:
        return 'youth'
    if p:
        return 'professional'
    return None


# Life stages each individual audience can be. Organisational audiences are
# not stage-gated at all.
_AUDIENCE_STAGES = {
    AUD_PASS_ON: ('youth', 'either'),
    AUD_CHARLIE: ('professional', 'either'),
}


# Which applicant kinds each audience can be. An audience whose kind is not
# in this set cannot apply, whatever the geography says.
_AUDIENCE_KINDS = {
    AUD_GII_US: ('organisation', 'either'),
    AUD_GII_LOCAL: ('organisation', 'either'),
    AUD_ACCELERATOR: ('organisation', 'either'),
    AUD_PASS_ON: ('individual', 'either'),
    AUD_CHARLIE: ('individual', 'either'),
}


# --------------------------------------------------------------------------
# Deadlines - the rule that matters most
# --------------------------------------------------------------------------

def parse_deadline(value):
    """A date from whatever the source gave us, or None.

    None is a legitimate answer and must stay distinguishable from "today":
    a rolling deadline is not an expired one, and treating an unparseable
    date as urgent would push junk to the top of his list.
    """
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    for fmt in ('%Y-%m-%d', '%d/%m/%Y', '%m/%d/%Y', '%d %B %Y', '%d %b %Y',
                '%B %d, %Y', '%b %d, %Y', '%Y/%m/%d', '%d-%m-%Y'):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    m = re.search(r'(20\d{2})-(\d{1,2})-(\d{1,2})', s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


def days_left(deadline, today=None):
    d = parse_deadline(deadline)
    if d is None:
        return None
    return (d - (today or date.today())).days


# Below this, surfacing it does more harm than good: he cannot assemble an
# application, and being shown something he has already lost is worse than
# being shown nothing.
MIN_DAYS_TO_BOTHER = 7


def deadline_state(deadline, today=None):
    """One of: 'passed', 'too_soon', 'live', 'rolling'."""
    n = days_left(deadline, today)
    if n is None:
        return 'rolling'
    if n < 0:
        return 'passed'
    if n < MIN_DAYS_TO_BOTHER:
        return 'too_soon'
    return 'live'


def is_showable(opp, today=None):
    """Never show a passed deadline. This is the hard rule."""
    return deadline_state(opp.get('deadline'), today) in ('live', 'rolling')


# --------------------------------------------------------------------------
# Matching
# --------------------------------------------------------------------------
# A profile is {'audience': ..., 'facts': {...}}. `facts` is whatever Charlie
# has confirmed - country, legal form, citizenship, age band - and the matcher
# only ever reasons from what is actually there. An absent fact produces a
# thing-to-check, never an assumption.

def match(opp, profile, today=None):
    """Score one opportunity against one profile, or None if it cannot apply.

    Returns {'score': int, 'why': [str], 'check': [str]}.

    `why` is mandatory and is the whole point: Charlie reads the reason and
    decides. `check` is what the matcher could not settle - the questions he
    should answer before spending a day on an application.
    """
    if not is_showable(opp, today):
        return None

    facts = (profile.get('facts') or {})
    aud = profile.get('audience')
    opp_scopes = opp.get('scopes') or infer_scopes(opp.get('title'),
                                                   opp.get('description'))
    why, check, score = [], [], 0

    # Does this fund an organisation or a person? Checked FIRST, because it
    # is the one thing that separates the five audiences from each other.
    # Geography cannot do that job: all five profiles share the same two
    # countries, so matching on geography alone put every listing under every
    # audience - a schools fund offered as training for Charlie, a youth
    # bursary offered to the 501(c)(3).
    kind = applicant_kind(opp)
    allowed = _AUDIENCE_KINDS.get(aud, ('organisation', 'individual', 'either'))
    if kind is not None and kind not in allowed:
        return None
    # And for the two individual audiences, which stage of life.
    stages = _AUDIENCE_STAGES.get(aud)
    if stages:
        stage = life_stage(opp)
        if stage is not None and stage not in stages:
            return None
        if stage is not None:
            why.append("aimed at %s" % {'youth': 'young people',
                                        'professional': 'working professionals',
                                        'either': 'any stage of career'}[stage])
            score += 10
    if kind is None:
        check.append("the listing does not say whether it funds an "
                     "organisation or a person - read it before starting")
    else:
        why.append("funds %s%s" % ("an " if kind == 'organisation' else
                                   "" if kind == 'either' else "an ",
                                   {'organisation': 'organisation',
                                    'individual': 'individual',
                                    'either': 'either organisations or people'}[kind]))
        score += 15

    # Geography. The strongest signal available, because it is the one thing
    # sources state plainly.
    countries = [_norm(c) for c in (facts.get('countries') or [])]
    geo_hit = False
    for label in opp_scopes:
        # Any country he has added, not a hardcoded pair. "for Nigeria"
        # matches the moment Nigeria is in his profile's countries.
        if label.startswith('for ') and _norm(label[4:]) in countries:
            why.append("open to %s, where you operate" % label[4:])
            score += 30
            geo_hit = True
        elif label in (SCOPE_AFRICA, SCOPE_WEST_AFRICA, SCOPE_EAST_AFRICA):
            why.append("%s, and you work across Africa" % label)
            score += 20
            geo_hit = True
        elif label == SCOPE_WORLD:
            why.append("open worldwide")
            score += 10
            geo_hit = True
    if not geo_hit and opp_scopes:
        # It named a geography and none of them is his. That is a real no.
        return None
    if not opp_scopes:
        check.append("no geography stated anywhere in the listing - confirm "
                     "it is not US-only or EU-only before you start")
        score += 5

    # Legal form, for the two organisational audiences.
    if aud == AUD_GII_US:
        if SCOPE_US_NGO_AFRICA in opp_scopes or facts.get('legal_form'):
            why.append("you are a %s" % (facts.get('legal_form') or
                                         "US 501(c)(3)"))
            score += 20
        if SCOPE_US_NGO_AFRICA in opp_scopes:
            score += 10
    elif aud == AUD_GII_LOCAL:
        if not facts.get('can_apply_independently'):
            check.append("can the Kenyan or Sierra Leonean entity apply in "
                         "its own name? Still unconfirmed, and it decides "
                         "whether this audience is open at all")
        else:
            why.append("locally registered, which this kind of funder usually "
                       "requires")
            score += 25

    # Charlie's own eligibility classes.
    if aud == AUD_CHARLIE:
        if SCOPE_US_VETERANS in opp_scopes:
            if facts.get('veteran'):
                why.append("veterans programme, and you served 7 years")
                score += 35
            else:
                check.append("veterans programme - confirm your discharge "
                             "paperwork covers it")
        if SCOPE_TEXAS in opp_scopes and 'texas' in [_norm(x) for x in
                                                     (facts.get('us_states') or [])]:
            why.append("Texas, where GII is incorporated")
            score += 20
        if not facts.get('citizenship'):
            check.append("which passport you hold - not recorded, and it is "
                         "usually the deciding field")

    # The pass-on audience. A miss here costs someone else an opportunity,
    # so the bar is deliberately lower and the checks are explicit.
    if aud == AUD_PASS_ON:
        band = facts.get('age_band')
        if band:
            why.append("your people are %s, which fits the usual youth bands"
                       % band)
            score += 10
        else:
            check.append("age band for the people you would pass this to - "
                         "not recorded, and youth awards are nearly always "
                         "age-gated")
        if facts.get('enrolment'):
            why.append("they are %s" % facts['enrolment'])
            score += 5
        else:
            check.append("whether they are in school, out of school, at "
                         "university or in vocational training")

    # Accelerators: the signal is in the words, not the geography.
    if aud == AUD_ACCELERATOR:
        blob = _norm('%s %s' % (opp.get('title'), opp.get('description')))
        cues = [c for c in ('accelerator', 'incubator', 'cohort', 'pitch',
                            'equity', 'pre-seed', 'seed round', 'fellowship',
                            'venture', 'demo day')
                if c in blob]
        if not cues:
            return None
        why.append("reads as a programme rather than a grant (%s)"
                   % ", ".join(cues[:3]))
        score += 25

    # Money and time, which decide whether it is worth his week.
    amt = opp.get('amount_usd')
    if isinstance(amt, (int, float)) and amt > 0:
        if amt >= 100000:
            why.append("$%s, which is material at GII's size" % f"{int(amt):,}")
            score += 15
        elif amt >= 10000:
            score += 8
    n = days_left(opp.get('deadline'), today)
    if n is not None and n >= 42:
        why.append("%d days to the deadline, so there is time to do it well" % n)
        score += 10
    elif n is not None:
        why.append("%d days left" % n)

    if not why:
        return None
    # Geography is a filter and a bonus, never a reason on its own. If the
    # only thing we can say is "it is open to a country you work in", that is
    # true of every audience at once and tells him nothing.
    geo_phrases = ('open to ', 'open worldwide', 'you work across Africa')
    substantive = [w for w in why if not any(p in w for p in geo_phrases)
                   and not re.match(r'^\d+ days left$', w)]
    if not substantive:
        return None
    return {'score': min(score, 100), 'why': why, 'check': check}


def match_all(opps, profiles, today=None):
    """Every (opportunity, profile) pair that holds, best first."""
    out = []
    for o in opps:
        for p in profiles:
            m = match(o, p, today)
            if m:
                out.append({'opportunity': o, 'profile': p,
                            'audience': p.get('audience'), **m})
    out.sort(key=lambda r: (-r['score'],
                            days_left(r['opportunity'].get('deadline'), today)
                            if days_left(r['opportunity'].get('deadline'), today)
                            is not None else 9999))
    return out


# --------------------------------------------------------------------------
# Source health - the thing his old scraper never had
# --------------------------------------------------------------------------

def source_health(sources, today=None, dark_after_days=21):
    """Which sources have gone quiet. Reported, not hidden.

    A source that stops yielding is indistinguishable from a quiet week
    unless you say how long it has been. 21 days is three missed scans.
    """
    today = today or date.today()
    dark, shaky, ok = [], [], []
    for s in sources:
        last = parse_deadline(s.get('last_yield_on'))
        name = s.get('name') or s.get('url') or '?'
        if s.get('last_error'):
            shaky.append({'name': name, 'why': str(s['last_error'])[:120]})
            continue
        if last is None:
            dark.append({'name': name, 'why': 'has never yielded anything'})
        elif (today - last).days >= dark_after_days:
            dark.append({'name': name,
                         'why': 'nothing for %d days' % (today - last).days})
        else:
            ok.append(name)
    return {'ok': ok, 'shaky': shaky, 'dark': dark,
            'healthy': not dark and not shaky}


# --------------------------------------------------------------------------
# The Sunday brief
# --------------------------------------------------------------------------

def brief(matches, scan, sources=None, today=None, told=None, max_per_aud=3):
    """The Sunday grants section, as the lines Ami should speak from.

    Always returns something. A quiet week said out loud is the point: a brief
    that only appears when there is news teaches him nothing about the weeks
    there is none, and "remind me to check" was half of what he asked for.
    """
    today = today or date.today()
    told = set(told or [])
    lines = []

    new = scan.get('new', 0)
    seen = scan.get('seen', 0)
    when = scan.get('ran_on') or 'this week'
    fresh = [m for m in matches
             if (m['opportunity'].get('id'), m['audience']) not in told]

    # One row per opportunity, under its strongest audience, with the other
    # audiences named on the same line. Showing the same accelerator three
    # times under three headings is how a weekly brief stops being read.
    best, also = {}, {}
    for m in fresh:
        oid = m['opportunity'].get('id')
        also.setdefault(oid, set()).add(m['audience'])
        if oid not in best or m['score'] > best[oid]['score']:
            best[oid] = m
    by_aud = {}
    for oid, m in best.items():
        m = dict(m, also=sorted(a for a in also[oid] if a != m['audience']))
        by_aud.setdefault(m['audience'], []).append(m)
    for rows in by_aud.values():
        rows.sort(key=lambda r: -r['score'])

    worth = sum(len(v) for k, v in by_aud.items() if k in FOCUS_AUDIENCES)
    # counted after dedupe, so "4 worth your time" means four opportunities
    # and not four (opportunity, audience) pairs
    head = ("GRANTS - scan ran %s, %d listings seen, %d new, %d worth your "
            "time." % (when, seen, new, worth))
    lines.append(head)

    if not fresh:
        lines.append("Nothing new that clears the bar. Say that in one line "
                     "and move on - do not go looking for something to offer.")
    else:
        for aud in FOCUS_AUDIENCES + [a for a in by_aud if a not in FOCUS_AUDIENCES]:
            rows = by_aud.get(aud) or []
            if not rows:
                continue
            lines.append("")
            lines.append("%s:" % AUDIENCE_LABELS.get(aud, aud))
            for m in rows[:max_per_aud]:
                o = m['opportunity']
                n = days_left(o.get('deadline'), today)
                when_s = ("%d days left" % n) if n is not None else "rolling"
                scopes = ", ".join(o.get('scopes') or
                                   infer_scopes(o.get('title'),
                                                o.get('description'))) or "scope not stated"
                extra = ("  [also fits: %s]" % ", ".join(
                    AUDIENCE_LABELS.get(a, a) for a in m['also'])) if m.get('also') else ""
                lines.append("  %s (%s) - %s - %s%s"
                             % (o.get('title'), o.get('funder') or 'unknown funder',
                                scopes, when_s, extra))
                lines.append("    looks like a fit: %s" % "; ".join(m['why']))
                if m['check']:
                    lines.append("    check first: %s" % "; ".join(m['check']))
                if o.get('url'):
                    lines.append("    %s" % o['url'])
            if len(rows) > max_per_aud:
                lines.append("  and %d more in this group." % (len(rows) - max_per_aud))

    if sources:
        h = source_health(sources, today)
        if h['dark'] or h['shaky']:
            lines.append("")
            lines.append("SOURCES NEEDING ATTENTION - tell him plainly, this is "
                         "how the last scraper lost his trust:")
            for s in (h['dark'] + h['shaky'])[:5]:
                lines.append("  %s - %s" % (s['name'], s['why']))

    lines.append("")
    lines.append("RULES: every line above is computed from stored listings. "
                 "Never add an opportunity that is not listed, never state "
                 "that he qualifies - say it looks like a fit and give the "
                 "reason - and never mention anything whose deadline has "
                 "passed. If there is nothing, one line is the right answer.")
    return "\n".join(lines)


def forwardable(m, today=None):
    """Audience D's real output: a message he can paste into WhatsApp.

    "so i can pass on to my guys in Sierra Leone and Kenya" is a sharing
    request, not a list request. A row in an app means he reads it, means to
    forward it, and does not.
    """
    o = m['opportunity']
    n = days_left(o.get('deadline'), today)
    bits = [str(o.get('title') or 'Opportunity')]
    if o.get('funder'):
        bits.append("From: %s" % o['funder'])
    if o.get('amount_text'):
        bits.append("Worth: %s" % o['amount_text'])
    if n is not None:
        d = parse_deadline(o.get('deadline'))
        bits.append("Closes: %s (%d days)" % (d.strftime('%d %b %Y'), n))
    else:
        bits.append("Closes: rolling - no fixed date")
    scopes = o.get('scopes') or infer_scopes(o.get('title'), o.get('description'))
    if scopes:
        bits.append("Who: %s" % ", ".join(scopes))
    if m.get('check'):
        bits.append("Check: %s" % m['check'][0])
    if o.get('url'):
        bits.append(o['url'])
    return "\n".join(bits)


# --------------------------------------------------------------------------
# The pipeline - applied or not, and what happened
# --------------------------------------------------------------------------
# "Ami should know everything happening. so she can tell me some grants worth
#  looking at and know if i applied or not and what the out come was. she
#  should be like a true partner with grants"
#
# A feed tells him what exists. A partner remembers what he did about it. The
# statuses below were derived from Charlie's real pipeline rather than
# invented, because the test of this model is whether it can hold the
# applications he actually has in flight - one of which is blocked on a
# document, one deliberately skipped, and one in the third phase of a
# multi-stage competition. A status set that cannot represent those is a
# status set that will be fought with every week.

ST_NEW = 'new'                  # found, not looked at
ST_WATCHING = 'watching'        # interested, not started
ST_PREPARING = 'preparing'      # working on it
ST_SUBMITTED = 'submitted'      # in, awaiting a decision
ST_SHORTLISTED = 'shortlisted'  # advanced; `stage` says how far
ST_WON = 'won'
ST_DECLINED = 'declined'
ST_NO_RESPONSE = 'no_response'  # never heard back, and that is an answer
ST_BLOCKED = 'blocked'          # needs something before it can move
ST_SKIPPED = 'skipped'          # decided against, on purpose
ST_EXPIRED = 'expired'          # deadline passed without applying

OPEN_STATUSES = (ST_NEW, ST_WATCHING, ST_PREPARING, ST_SUBMITTED, ST_SHORTLISTED,
                 ST_BLOCKED)
CLOSED_STATUSES = (ST_WON, ST_DECLINED, ST_NO_RESPONSE, ST_SKIPPED, ST_EXPIRED)

# Never raised again unasked. A skip was a decision; re-offering it is how an
# assistant starts feeling like a nag.
NEVER_RERAISE = (ST_SKIPPED, ST_DECLINED, ST_WON, ST_EXPIRED)

STATUS_LABELS = {
    ST_NEW: 'not looked at yet', ST_WATCHING: 'watching',
    ST_PREPARING: 'being written', ST_SUBMITTED: 'submitted, waiting',
    ST_SHORTLISTED: 'shortlisted', ST_WON: 'won', ST_DECLINED: 'declined',
    ST_NO_RESPONSE: 'never heard back', ST_BLOCKED: 'blocked',
    ST_SKIPPED: 'skipped on purpose', ST_EXPIRED: 'deadline went past',
}

# How long after an expected decision date before chasing is reasonable.
CHASE_AFTER_DAYS = 21


def pipeline_nudges(apps, today=None):
    """What a partner would raise unprompted. Ordered by urgency.

    Each item is {'kind', 'urgency', 'line', 'app'}. `urgency` is 1 (say it
    now) to 3 (mention if there is room). Nothing here invents a fact: every
    line is built from a stored field, and where a field is missing it says
    the field is missing rather than guessing what it would have been.
    """
    today = today or date.today()
    out = []

    for a in (apps or []):
        st = a.get('status')
        name = a.get('title') or 'an application'
        n_dead = days_left(a.get('deadline'), today)
        n_dec = days_left(a.get('decision_due'), today)

        # 1. A decision that should have arrived and did not. The most
        #    valuable thing on this list: silence from a funder is easy to
        #    mistake for "still waiting" for months.
        if st in (ST_SUBMITTED, ST_SHORTLISTED) and n_dec is not None and \
                n_dec <= -CHASE_AFTER_DAYS:
            out.append({'kind': 'chase', 'urgency': 1, 'app': a,
                        'line': "%s: the decision was expected %d days ago and "
                                "nothing has come. Worth chasing them."
                                % (name, -n_dec)})

        # 2. A deadline closing while it is still only being watched.
        elif st in (ST_NEW, ST_WATCHING) and n_dead is not None and 0 <= n_dead <= 21:
            out.append({'kind': 'closing', 'urgency': 1 if n_dead <= 10 else 2,
                        'app': a,
                        'line': "%s closes in %d days and is still only at "
                                "'%s'. Decide now or let it go deliberately."
                                % (name, n_dead, STATUS_LABELS.get(st, st))})

        # 3. Being written, with the deadline close.
        elif st == ST_PREPARING and n_dead is not None and 0 <= n_dead <= 14:
            out.append({'kind': 'finish', 'urgency': 1, 'app': a,
                        'line': "%s is due in %d days and still being written."
                                % (name, n_dead)})

        # 4. Blocked, and nothing has moved it.
        elif st == ST_BLOCKED:
            blocker = a.get('blocked_on') or 'something unrecorded'
            extra = ""
            if n_dead is not None and n_dead >= 0:
                extra = " Deadline is %d days out." % n_dead
            out.append({'kind': 'blocked', 'urgency': 2, 'app': a,
                        'line': "%s is still blocked on %s.%s"
                                % (name, blocker, extra)})

        # 5. A deadline that went past while it was open. Said once, plainly,
        #    and then the row is closed - a partner notes it, does not nag.
        if st in (ST_NEW, ST_WATCHING, ST_PREPARING) and n_dead is not None \
                and n_dead < 0:
            out.append({'kind': 'missed', 'urgency': 2, 'app': a,
                        'line': "%s closed %d days ago and was never submitted. "
                                "Marking it as gone." % (name, -n_dead)})

        # 6. Obligations that came with a win. These are the easiest thing in
        #    the world to forget and the most expensive to miss.
        if st == ST_WON and a.get('obligations'):
            for ob in a['obligations']:
                od = days_left(ob.get('due'), today)
                if od is not None and od <= 30:
                    out.append({'kind': 'obligation',
                                'urgency': 1 if od <= 14 else 2, 'app': a,
                                'line': "%s: you committed to %s, due in %d days."
                                        % (name, ob.get('what'), od)})

        # 9. A decision due soon. IEEE CTU's Phase 3 result is six days out
        #    and nothing fired for it, which is exactly the kind of thing a
        #    partner would have in mind.
        if st in (ST_SUBMITTED, ST_SHORTLISTED) and n_dec is not None \
                and 0 <= n_dec <= 14:
            stage = (" (%s)" % a['stage']) if a.get('stage') else ""
            out.append({'kind': 'decision_soon', 'urgency': 2, 'app': a,
                        'line': "%s%s: a decision is expected in %d days."
                                % (name, stage, n_dec)})

        # 8. Submitted with no expected decision date. Quiet but important:
        #    without it she can NEVER tell him a decision is overdue, so the
        #    application can sit forgotten for a year. One low line.
        if st in (ST_SUBMITTED, ST_SHORTLISTED) and not a.get('decision_due'):
            out.append({'kind': 'no_decision_date', 'urgency': 3, 'app': a,
                        'line': "%s: no expected decision date recorded, so I "
                                "cannot tell you when it is worth chasing. "
                                "Worth finding out." % name})

        # 7. Declined with no feedback is worth one line, because the useful
        #    move is asking why before reapplying.
        if st == ST_DECLINED and not a.get('feedback') and a.get('reapply_cycle'):
            out.append({'kind': 'reapply', 'urgency': 3, 'app': a,
                        'line': "%s was declined with no feedback. Before the "
                                "%s cycle, ask them what was missing."
                                % (name, a['reapply_cycle'])})

    out.sort(key=lambda r: (r['urgency'], r['line']))
    return out


def pipeline_summary(apps, today=None):
    """Counts by status, for the one-line version."""
    today = today or date.today()
    counts = {}
    for a in (apps or []):
        counts[a.get('status')] = counts.get(a.get('status'), 0) + 1
    live = sum(counts.get(s, 0) for s in OPEN_STATUSES)
    return {'counts': counts, 'open': live,
            'submitted': counts.get(ST_SUBMITTED, 0) + counts.get(ST_SHORTLISTED, 0),
            'won': counts.get(ST_WON, 0), 'declined': counts.get(ST_DECLINED, 0)}


def suppress_ids(apps):
    """Opportunity ids that must not be offered again as if they were new."""
    return {a.get('opportunity_id') or a.get('id') for a in (apps or [])
            if a.get('status') in NEVER_RERAISE}


def pipeline_section(apps, today=None, max_lines=6):
    """The pipeline half of the Sunday brief.

    Deliberately separate from the discovery half: what he should do about
    what he already started matters more than what is new, and burying it
    under new listings gets it skipped.
    """
    today = today or date.today()
    nudges = pipeline_nudges(apps, today)
    s = pipeline_summary(apps, today)
    lines = ["YOUR APPLICATIONS - %d open, %d waiting on a decision, "
             "%d won, %d declined."
             % (s['open'], s['submitted'], s['won'], s['declined'])]
    if not nudges:
        lines.append("Nothing needs chasing or finishing this week.")
        return "\n".join(lines)
    for n in nudges[:max_lines]:
        lines.append("  - " + n['line'])
    if len(nudges) > max_lines:
        lines.append("  and %d more, less urgent." % (len(nudges) - max_lines))
    lines.append("Say only what is actionable. Never invent a status he did "
                 "not give you, and if a field is missing say it is missing.")
    return "\n".join(lines)
