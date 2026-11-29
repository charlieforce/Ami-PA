"""Astronomy for Ami's stargazing module.

Pure computation. Imports nothing from app.py, so it can be tested on its
own and cannot create an import cycle. The database, the routing and the
nudge all live in app.py and call in here.

Two rules this module exists to enforce:

  1. It never reports a RISE time. Charlie observes from a balcony with a
     forest hill to the east blocked to 30 degrees and buildings to the
     south blocked to 20. An object that rises at 19:00 in the east is
     not visible until roughly 21:00. Every window here is the window
     during which the object clears HIS horizon.

  2. It never invents a target. Everything comes from ephem against a
     real date and a real site. This project's worst answers have all
     come from improvising where a lookup failed.

Expectations are kept honest on purpose. A 62mm shows Saturn's rings as a
small sharp oval and most galaxies as faint smudges. Over-promising means
he carries a tripod downstairs for nothing.
"""

import ephem
import json
import math
import urllib.request
import urllib.error
from datetime import datetime, timedelta

# One fist at arm's length, pivoting at the eye. Straight up is 9 fists -
# the check that caught a horizon survey taken from waist level, which had
# produced 13 fists (130 degrees, i.e. behind him).
FIST_DEG = 10.0

# Above this, don't promise a clear night.
CLOUD_SKIP_PCT = 40

# A gap this wide between two measured horizon bearings means any bearing
# inside it is a guess, and gets said so rather than silently interpolated.
#
# 120 rather than 90 on purpose. Charlie's balcony survey has three points:
# 100 (forest hill, 30 deg), 164 (buildings, 20 deg) and 264 (open Atlantic,
# 0 deg). That makes the 164-264 arc 100 degrees wide - bracketed by two real
# measurements, and fair to interpolate across. The arc running 264 round
# through north to 100 is 196 degrees with nothing measured inside it, which
# is not. At 90 the honest flag fired on bearings he had actually surveyed,
# and a caveat that appears everywhere is a caveat nobody reads.
MASK_GAP_TRUST_DEG = 120


# --------------------------------------------------------------------------
# The horizon mask
# --------------------------------------------------------------------------

def mask_blocked_alt(mask, az_deg):
    """Altitude blocked at a bearing, and whether we actually measured it.

    `mask` is a list of {'az': degrees, 'alt': degrees} as measured on site.
    Returns (blocked_alt_deg, measured) where measured is False when the
    bearing sits inside an arc wider than MASK_GAP_TRUST_DEG between two
    measurements - the northern half of Charlie's balcony, for instance,
    which has never been surveyed.
    """
    if not mask:
        return 0.0, False
    pts = sorted(({'az': float(m['az']) % 360.0, 'alt': float(m['alt'])}
                  for m in mask), key=lambda m: m['az'])
    az = float(az_deg) % 360.0

    if len(pts) == 1:
        return pts[0]['alt'], False

    for i in range(len(pts)):
        a, b = pts[i], pts[(i + 1) % len(pts)]
        span = (b['az'] - a['az']) % 360.0
        off = (az - a['az']) % 360.0
        if off <= span:
            if span <= 0:
                return a['alt'], True
            frac = off / span
            alt = a['alt'] + frac * (b['alt'] - a['alt'])
            return alt, span <= MASK_GAP_TRUST_DEG
    return pts[0]['alt'], False


def in_view_arc(site, az_deg):
    """Whether this bearing is in the arc the site can actually see.

    A balcony is not a field. Charlie's front balcony looks out over the
    forest hill (100), the southern buildings (164) and the Atlantic (264);
    behind him, through north, is his own house, and no horizon measurement
    describes a wall. Without this the module interpolated a gentle 0-to-30
    degree slope across 196 degrees of masonry and offered him nine targets
    that peak behind the building he was standing in.

    `view_from_az` to `view_to_az` is read clockwise. A site with neither
    sees the whole sky, which is right for an open site like River No. 2.
    """
    a, b = site.get('view_from_az'), site.get('view_to_az')
    if a is None or b is None:
        return True
    az = float(az_deg) % 360.0
    a, b = float(a) % 360.0, float(b) % 360.0
    span = (b - a) % 360.0
    if span == 0:
        return True
    return ((az - a) % 360.0) <= span


def mask_estimated_at(mask, az_deg):
    """True when the blocked altitude at this bearing rests on an estimate.

    Charlie measured the forest hill and the southern buildings with fists.
    The northern point came from him saying it was "like the south" - a good
    answer, and not the same kind of fact. Kept separate so Ami can say so
    once in an answer rather than hedging every line of it, and so a later
    real measurement is a visible upgrade rather than a silent overwrite.
    """
    if not mask:
        return True
    pts = sorted(({'az': float(m['az']) % 360.0,
                   'est': bool(m.get('estimated'))} for m in mask),
                 key=lambda m: m['az'])
    az = float(az_deg) % 360.0
    if len(pts) == 1:
        return pts[0]['est']
    for i in range(len(pts)):
        a, b = pts[i], pts[(i + 1) % len(pts)]
        span = (b['az'] - a['az']) % 360.0
        off = (az - a['az']) % 360.0
        if off <= span:
            return a['est'] or b['est']
    return True


def compass(az_deg):
    """16-point compass name for a bearing."""
    names = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE',
             'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW']
    return names[int((float(az_deg) % 360.0) / 22.5 + 0.5) % 16]


def fists(alt_deg):
    """Altitude in fists at arm's length, how he actually measures."""
    return round(float(alt_deg) / FIST_DEG, 1)


def landmark_for(site, az_deg):
    """What he is looking at on that bearing, in his own words."""
    best, best_gap = None, 999.0
    for m in (site.get('mask') or []):
        gap = abs(((float(m['az']) - float(az_deg) + 180.0) % 360.0) - 180.0)
        if gap < best_gap and m.get('landmark'):
            best, best_gap = m.get('landmark'), gap
    return best if best_gap <= 35 else None


# --------------------------------------------------------------------------
# Observer and the dark window
# --------------------------------------------------------------------------

def _observer(site, when=None):
    o = ephem.Observer()
    o.lat = str(site['lat'])
    o.lon = str(site['lon'])
    o.elevation = float(site.get('elevation_m') or 0)
    # Real refraction and real temperature beat the library defaults on a
    # humid coast, but neither moves anything by a degree. Left as given.
    if when is not None:
        o.date = when
    return o


def dark_window(site, when=None):
    """Tonight's usable darkness, plus the moon, in UTC.

    Freetown is UTC+0, so these read as local times without conversion.
    Nautical dusk is when the sky is dark enough for bright things;
    astronomical dusk is when it is properly dark.
    """
    base = when or datetime.utcnow()
    o = _observer(site, base)
    sun = ephem.Sun()

    out = {}
    for label, horizon in (('nautical', '-12'), ('astronomical', '-18')):
        o.horizon = horizon
        o.date = base
        try:
            dusk = o.next_setting(sun, use_center=True).datetime()
        except (ephem.AlwaysUpError, ephem.NeverUpError):
            dusk = None
        try:
            dawn = o.next_rising(sun, use_center=True).datetime()
        except (ephem.AlwaysUpError, ephem.NeverUpError):
            dawn = None
        out[label] = {'dusk': dusk, 'dawn': dawn}

    o.horizon = '0'
    o.date = base
    moon = ephem.Moon()
    moon.compute(o)
    # Read the phase HERE, before anything else touches this body.
    # next_rising and next_setting recompute the body at the time they find,
    # so reading moon.phase after them reports the phase at the next moonrise
    # or moonset - which can be most of a day away. Measured at 2026-11-29
    # 12:00 from the balcony: 69.3% straight after compute, 64.0% after
    # next_rising, 58.2% after next_setting, because the moon had already set
    # at 11:38 and next_setting jumped to the following day. 60% is the
    # threshold that drops faint targets, so the stale number put nebulae back
    # on the list for a night the moon will drown them.
    illum = float(moon.phase)
    try:
        m_rise = o.next_rising(moon).datetime()
    except (ephem.AlwaysUpError, ephem.NeverUpError):
        m_rise = None
    o.date = base
    try:
        m_set = o.next_setting(moon).datetime()
    except (ephem.AlwaysUpError, ephem.NeverUpError):
        m_set = None
    out['moon'] = {
        'illumination_pct': round(illum, 1),
        'rise': m_rise,
        'set': m_set,
        'washes_out_faint': illum >= 60,
        'note': _moon_note(illum),
    }
    return out


def _moon_note(illum):
    if illum < 10:
        return "New moon - the darkest sky you will get this month."
    if illum < 35:
        return "A thin moon. Faint things are still worth trying."
    if illum < 60:
        return "Half a moon. Clusters and planets are fine, nebulae are washed."
    if illum < 85:
        return ("A bright moon - it will drown anything faint. Planets, the "
                "moon itself and the brighter clusters only.")
    return ("Near full. Look at the moon, look at the planets, and do not "
            "bother with anything faint tonight.")


# --------------------------------------------------------------------------
# The catalogue
# --------------------------------------------------------------------------
# Deep-sky objects within reach of a 62mm from 8 degrees north. Each carries
# what he will ACTUALLY see, not what the photographs show. Magnitudes are
# approximate and are used only for ordering and for the moon warning.

_DSO = [
    ("Omega Centauri", "NGC 5139", "13:26:47", "-47:28:46", 3.9,
     "The finest globular in the sky. A fat grainy ball - not resolved into "
     "stars at 26x, but unmistakably not a star."),
    ("Eta Carinae Nebula", "NGC 3372", "10:45:03", "-59:52:04", 1.0,
     "Huge and bright, but it only just clears your rooftops. Minutes, not "
     "hours."),
    ("Orion Nebula", "M42", "05:35:17", "-05:23:28", 4.0,
     "The best deep-sky object for this scope. A grey-green fan with four "
     "stars inside it."),
    ("Pleiades", "M45", "03:47:24", "+24:07:00", 1.6,
     "Wider than your 20mm's field at about 1.9 degrees, so you will see "
     "most of it rather than all of it."),
    ("Andromeda Galaxy", "M31", "00:42:44", "+41:16:09", 3.4,
     "A large faint oval smudge. No spiral arms in a 62mm - nobody sees "
     "those by eye."),
    ("Beehive Cluster", "M44", "08:40:24", "+19:59:00", 3.1,
     "Loose and bright, and big enough that low power suits it best."),
    ("Jewel Box", "NGC 4755", "12:53:42", "-60:21:00", 4.2,
     "A tight knot of coloured stars. Low in the south, so it fights your "
     "buildings."),
    ("Double Cluster", "NGC 869", "02:19:00", "+57:07:42", 5.3,
     "Two clusters in one field. Rewards the widest eyepiece you have."),
    ("Lagoon Nebula", "M8", "18:03:37", "-24:23:12", 6.0,
     "A bright patch with a star cluster sitting in it."),
    ("M22", "NGC 6656", "18:36:24", "-23:54:12", 5.1,
     "A big bright globular, higher in your sky than Omega Centauri and "
     "easier to find."),
    ("Hercules Cluster", "M13", "16:41:41", "+36:27:37", 5.8,
     "A round grey glow that brightens towards the middle."),
    ("Albireo", "Beta Cygni", "19:30:43", "+27:57:35", 3.1,
     "A gold and blue double star. One of the few things a small scope "
     "shows better than a big one."),
    ("Carina Nebula region", "IC 2602", "10:42:58", "-64:24:00", 1.9,
     "The Southern Pleiades. Very low from Freetown."),
    ("Acrux", "Alpha Crucis", "12:26:36", "-63:05:57", 0.8,
     "The foot of the Southern Cross. From 8 degrees north it tops out "
     "around 18 degrees, below your rooflines - the top of the Cross shows, "
     "the foot does not."),
]

_PLANETS = [
    ("Moon", ephem.Moon, "Craters along the terminator are the best sight in "
                         "any small scope. Avoid full moon - it is flat."),
    ("Venus", ephem.Venus, "A brilliant white crescent or disc. No surface "
                           "detail, ever."),
    ("Mars", ephem.Mars, "A small orange disc. Markings only near opposition "
                         "and only on a steady night."),
    ("Jupiter", ephem.Jupiter, "Two grey cloud belts and four moons in a line "
                               "beside it. Changes every night."),
    ("Saturn", ephem.Saturn, "The rings as a small sharp oval. Small, but the "
                             "one that makes people gasp."),
    ("Mercury", ephem.Mercury, "Only ever in twilight, low down. A tiny "
                               "half-lit disc if the air is steady."),
    ("Uranus", ephem.Uranus, "A faint blue-grey dot. Identifiable, not "
                             "interesting, in 62mm."),
]


def _dso_body(name, desig, ra, dec, mag):
    return ephem.readdb("%s,f|M,%s,%s,%.1f,2000" % (name, ra, dec, mag))


# --------------------------------------------------------------------------
# Visibility against HIS horizon
# --------------------------------------------------------------------------

def _clear_windows(site, body, start, end, step_min=5):
    """Intervals between start and end where the body is above the mask.

    Sampled rather than solved. The mask is piecewise linear in bearing and
    the body moves in both coordinates, so there is no clean analytic form -
    and a 5 minute sample is far finer than the question deserves.
    """
    o = _observer(site)
    windows, cur = [], None
    best = None
    t = start
    while t <= end:
        o.date = t
        body.compute(o)
        alt = math.degrees(float(body.alt))
        az = math.degrees(float(body.az)) % 360.0
        blocked, measured = mask_blocked_alt(site.get('mask'), az)
        up = alt > blocked and alt > 0 and in_view_arc(site, az)
        if up:
            # `measured` belongs to the PEAK bearing, which is the one the
            # pointing card tells him to face. Carrying it as an AND across
            # the whole window flagged almost everything, because an object
            # tracking across the sky for four hours sweeps a wide arc and
            # most arcs here touch the unsurveyed north.
            est = mask_estimated_at(site.get('mask'), az)
            if cur is None:
                cur = {'from': t, 'to': t, 'peak_alt': alt, 'peak_az': az,
                       'measured': measured, 'estimated': est,
                       'az_min': az, 'az_max': az}
            else:
                cur['to'] = t
                cur['az_min'] = min(cur['az_min'], az)
                cur['az_max'] = max(cur['az_max'], az)
                if alt > cur['peak_alt']:
                    cur['peak_alt'], cur['peak_az'] = alt, az
                    cur['measured'], cur['estimated'] = measured, est
        elif cur is not None:
            windows.append(cur)
            cur = None
        t += timedelta(minutes=step_min)
    if cur is not None:
        windows.append(cur)

    for w in windows:
        if best is None or w['peak_alt'] > best['peak_alt']:
            best = w
    return windows, best


def targets_tonight(site, when=None, min_minutes=20):
    """What actually clears his horizon during tonight's darkness.

    Returns a list ordered by how good it will look, each with the window
    during which it is above HIS obstructions - never a rise time.
    """
    dark = dark_window(site, when)
    naut = dark['nautical']
    start = naut['dusk']
    end = naut['dawn']
    if not start or not end:
        return {'dark': dark, 'targets': [], 'reason': 'no dark window tonight'}
    if end <= start:
        end = start + timedelta(hours=10)

    moon_bright = dark['moon']['washes_out_faint']
    out = []

    for name, factory, what in _PLANETS:
        body = factory()
        wins, best = _clear_windows(site, body, start, end)
        if not best:
            continue
        mins = (best['to'] - best['from']).total_seconds() / 60.0
        if mins < min_minutes:
            continue
        out.append(_target_row(site, name, None, best, mins, what,
                               kind='planet', faint=False))

    for name, desig, ra, dec, mag, what in _DSO:
        body = _dso_body(name, desig, ra, dec, mag)
        wins, best = _clear_windows(site, body, start, end)
        if not best:
            continue
        mins = (best['to'] - best['from']).total_seconds() / 60.0
        if mins < min_minutes:
            continue
        faint = mag >= 5.0
        if moon_bright and faint:
            continue
        out.append(_target_row(site, name, desig, best, mins, what,
                               kind='deep sky', faint=faint, mag=mag))

    out.sort(key=lambda r: (-r['peak_alt_deg'], r['name']))
    return {'dark': dark, 'targets': out, 'reason': None}


def _target_row(site, name, desig, win, mins, what, kind, faint, mag=None):
    az = win['peak_az']
    lm = landmark_for(site, az)
    return {
        'name': name,
        'designation': desig,
        'kind': kind,
        'magnitude': mag,
        'from': win['from'],
        'to': win['to'],
        'minutes': int(mins),
        'peak_alt_deg': round(win['peak_alt'], 1),
        'peak_alt_fists': fists(win['peak_alt']),
        'peak_az_deg': round(az, 1),
        'compass': compass(az),
        'landmark': lm,
        'bearing_measured': win['measured'],
        'bearing_estimated': win.get('estimated', False),
        'what_you_will_see': what,
        'faint': faint,
    }


def pointing_line(row):
    """One line telling him where to put the tube."""
    bits = ["%s %d degrees" % (row['compass'], round(row['peak_az_deg']))]
    if row['landmark']:
        bits.append("over the %s" % row['landmark'])
    line = ", ".join(bits)
    return ("%s - %s up, about %s fists above the horizon"
            % (line, "%g degrees" % row['peak_alt_deg'], row['peak_alt_fists']))


# --------------------------------------------------------------------------
# Eyepiece, by what the air will hold rather than by target
# --------------------------------------------------------------------------

def magnification(scope, eyepiece):
    try:
        return float(scope['focal_length_mm']) / float(eyepiece['focal_mm'])
    except (KeyError, TypeError, ZeroDivisionError):
        return None


def exit_pupil_mm(scope, eyepiece):
    m = magnification(scope, eyepiece)
    if not m:
        return None
    return float(scope['aperture_mm']) / m


def true_field_deg(scope, eyepiece):
    m = magnification(scope, eyepiece)
    if not m or not eyepiece.get('afov_deg'):
        return None
    return float(eyepiece['afov_deg']) / m


def max_useful_power(scope):
    """Two times the aperture in millimetres, the usual ceiling."""
    return 2.0 * float(scope['aperture_mm'])


def eyepiece_advice(scope, eyepieces, humidity_pct=None, cloud_pct=None):
    """Which eyepiece to start with, and an honest word about the others.

    Deliberately recommends by what tonight's air will support, not by what
    the target is. On a humid coastal night it says 26x and means it.
    """
    ceiling = max_useful_power(scope)
    rows = []
    for e in eyepieces:
        m = magnification(scope, e)
        if not m:
            continue
        rows.append({
            'name': e.get('name') or ('%smm' % e.get('focal_mm')),
            'focal_mm': float(e['focal_mm']),
            'power': round(m),
            'exit_pupil_mm': round(exit_pupil_mm(scope, e), 2),
            'true_field_deg': (round(true_field_deg(scope, e), 2)
                               if true_field_deg(scope, e) else None),
            'over_ceiling': m > ceiling,
            'exit_pupil_too_small': exit_pupil_mm(scope, e) < 0.5,
        })
    rows.sort(key=lambda r: r['power'])

    steady = True
    if humidity_pct is not None and float(humidity_pct) > 85:
        steady = False
    if cloud_pct is not None and float(cloud_pct) > 30:
        steady = False

    usable = [r for r in rows
              if not r['over_ceiling'] and not r['exit_pupil_too_small']]
    start = usable[0] if usable else (rows[0] if rows else None)
    if steady and len(usable) > 1:
        start = usable[len(usable) // 2]

    warnings = []
    for r in rows:
        why = []
        if r['over_ceiling']:
            why.append("%dx is past this scope's useful ceiling of about %dx"
                       % (r['power'], round(ceiling)))
        if r['exit_pupil_too_small']:
            why.append("the exit pupil is %.2fmm, under the 0.5mm where the "
                       "image dims and you start seeing floaters in your own "
                       "eye" % r['exit_pupil_mm'])
        if r['focal_mm'] <= 5:
            why.append("eye relief on a %gmm Plossl is about 3mm - eyelash on "
                       "glass" % r['focal_mm'])
        if why:
            warnings.append({'name': r['name'], 'why': why})

    gap = None
    if rows and not any(40 <= r['power'] <= 80 for r in rows):
        gap = ("A 9mm would transform this scope - about %dx, a 1.07mm exit "
               "pupil, comfortable eye relief, and squarely in the range this "
               "air will actually hold. A 2x Barlow on the 20mm gets you "
               "close for less money."
               % round(float(scope['focal_length_mm']) / 9.0))

    return {
        'eyepieces': rows,
        'start_with': start,
        'ceiling_power': round(ceiling),
        'air_is_steady': steady,
        'warnings': warnings,
        'gap_advice': gap,
    }


# --------------------------------------------------------------------------
# Weather - Open-Meteo, keyless
# --------------------------------------------------------------------------

def _openmeteo(lat, lon, timeout=8):
    url = ("https://api.open-meteo.com/v1/forecast"
           "?latitude=%.4f&longitude=%.4f"
           "&hourly=cloud_cover,relative_humidity_2m,visibility,precipitation_probability"
           "&forecast_days=2&timezone=UTC" % (float(lat), float(lon)))
    req = urllib.request.Request(url, headers={'User-Agent': 'AmiPA/1.0'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8'))


def weather_for_window(site, start, end, fetch=None):
    """Hourly cloud, humidity and visibility for the dark hours only.

    `fetch` is injectable so this can be tested without a network call.
    Returns {'ok': bool, ...}; ok False means we could not tell, which is
    never reported as a clear night.
    """
    if start is None or end is None:
        return {'ok': False, 'error': 'no dark window'}
    try:
        data = (fetch or _openmeteo)(site['lat'], site['lon'])
    except Exception as e:
        return {'ok': False, 'error': 'weather unavailable: %r' % (e,)}

    h = (data or {}).get('hourly') or {}
    times = h.get('time') or []
    if not times:
        return {'ok': False, 'error': 'no hourly data'}

    rows = []
    for i, t in enumerate(times):
        try:
            when = datetime.strptime(t, '%Y-%m-%dT%H:%M')
        except ValueError:
            continue
        if when < start - timedelta(minutes=30) or when > end + timedelta(minutes=30):
            continue
        rows.append({
            'time': when,
            'cloud_pct': _at(h.get('cloud_cover'), i),
            'humidity_pct': _at(h.get('relative_humidity_2m'), i),
            'visibility_m': _at(h.get('visibility'), i),
            'rain_pct': _at(h.get('precipitation_probability'), i),
        })
    if not rows:
        return {'ok': False, 'error': 'no hours inside the dark window'}

    clouds = [r['cloud_pct'] for r in rows if r['cloud_pct'] is not None]
    hums = [r['humidity_pct'] for r in rows if r['humidity_pct'] is not None]
    best = min(rows, key=lambda r: (r['cloud_pct'] if r['cloud_pct'] is not None else 101))
    clear_hours = [r for r in rows
                   if r['cloud_pct'] is not None and r['cloud_pct'] <= CLOUD_SKIP_PCT]

    return {
        'ok': True,
        'hours': rows,
        'mean_cloud_pct': round(sum(clouds) / len(clouds), 1) if clouds else None,
        'min_cloud_pct': min(clouds) if clouds else None,
        'mean_humidity_pct': round(sum(hums) / len(hums), 1) if hums else None,
        'best_hour': best,
        'clear_hours': clear_hours,
        'worth_it': bool(clear_hours),
    }


def _at(seq, i):
    try:
        return seq[i]
    except (TypeError, IndexError):
        return None


# --------------------------------------------------------------------------
# Season - encoded rather than discovered each year
# --------------------------------------------------------------------------

def season_note(when=None):
    m = (when or datetime.utcnow()).month
    if 5 <= m <= 10:
        return ("Rainy season in Freetown - May to October. There is usually "
                "nothing to observe, and a clear gap is the exception rather "
                "than the forecast.")
    if m == 12 or m <= 3:
        return ("Harmattan season - Saharan dust comes down the coast from "
                "about December. Transparency can collapse while the cloud "
                "forecast still reports a clear sky, so a '0% cloud' night "
                "can still look milky. Trust your eyes over the number.")
    return None


# --------------------------------------------------------------------------
# The whole verdict
# --------------------------------------------------------------------------

def tonight(site, scope=None, eyepieces=None, when=None, fetch=None):
    """Everything for one night at one site. The one function app.py needs."""
    base = when or datetime.utcnow()
    t = targets_tonight(site, base)
    dark = t['dark']
    naut = dark['nautical']
    wx = weather_for_window(site, naut['dusk'], naut['dawn'], fetch=fetch)

    hum = wx.get('mean_humidity_pct') if wx.get('ok') else None
    cld = wx.get('mean_cloud_pct') if wx.get('ok') else None
    kit = (eyepiece_advice(scope, eyepieces or [], hum, cld)
           if scope and eyepieces else None)

    verdict, why = _verdict(t, wx, dark)
    est = [r['name'] for r in t['targets'] if r.get('bearing_estimated')]
    unsurveyed = [r['name'] for r in t['targets'] if not r.get('bearing_measured')]
    caveats = []
    if est:
        caveats.append("The horizon to the north is an estimate you gave me "
                       "rather than something you measured, so the window for "
                       "%s could be out. Count the fists to the rooftops north "
                       "of you some evening and I will put the real number in."
                       % _and_list(est))
    if unsurveyed:
        caveats.append("Those bearings fall in an arc of your horizon that has "
                       "never been surveyed at all: %s." % _and_list(unsurveyed))
    return {
        'site': site.get('name'),
        'horizon_caveats': caveats,
        'for_night_of': base.strftime('%Y-%m-%d'),
        'dark': dark,
        'weather': wx,
        'targets': t['targets'],
        'kit': kit,
        'season_note': season_note(base),
        'verdict': verdict,
        'why': why,
        'dew_shield': ("Coastal humidity - take the dew shield, or the "
                       "objective will fog within the hour."),
    }


def _verdict(t, wx, dark):
    why = []
    if not t['targets']:
        why.append("nothing clears your horizon during tonight's darkness")
        return 'skip', why
    if not wx.get('ok'):
        why.append("could not reach the forecast, so this is the sky only - "
                   "look outside before carrying anything downstairs")
        return 'unknown', why
    if not wx.get('worth_it'):
        why.append("cloud stays above %d%% right through the dark hours "
                   "(mean %s%%)" % (CLOUD_SKIP_PCT, wx.get('mean_cloud_pct')))
        return 'skip', why

    why.append("%d hour(s) under %d%% cloud" % (len(wx['clear_hours']), CLOUD_SKIP_PCT))
    why.append("%d target(s) clear of your obstructions" % len(t['targets']))
    if dark['moon']['washes_out_faint']:
        why.append("moon %.0f%% lit, so faint things are out"
                   % dark['moon']['illumination_pct'])
    if wx.get('mean_humidity_pct') and wx['mean_humidity_pct'] > 85:
        why.append("humidity %.0f%% - keep the power low" % wx['mean_humidity_pct'])
    return 'go', why


def _and_list(items, cap=3):
    """Names in prose, capped - Ami says these out loud and nine in a row
    is a list, not a sentence."""
    items = list(items)
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) > cap:
        rest = len(items) - cap
        return "%s and %d other%s" % (", ".join(items[:cap]), rest,
                                      "" if rest == 1 else "s")
    return ", ".join(items[:-1]) + " and " + items[-1]


# --------------------------------------------------------------------------
# Teaching - he is starting from zero and asked to be taught as things turn up
# --------------------------------------------------------------------------
# Charlie: "She should assume I am completely new to astronomy and teach me
# things as we find things but take her time to teach me."
#
# So this is not a syllabus to be worked through on a schedule. Every concept
# carries a `when` test against tonight's actual sky, and a lesson is only
# offered when the thing it explains is up there to look at. The rings get
# taught on a night Saturn clears his buildings, not in week three.
#
# One lesson a session, chosen from what has not been taught yet. The app
# records what landed so she builds rather than repeats.

def _has(targets, *names):
    low = [t['name'].lower() for t in targets]
    return any(any(n.lower() in l for l in low) for n in names)


def _kind(targets, kind):
    return any(t['kind'] == kind for t in targets)


CURRICULUM = [
    # (key, title, when(ctx) -> bool, what she should actually cover)
    ("dark_adaptation", "Why you wait twenty minutes before you judge anything",
     lambda c: True,
     "His eyes take about 20 minutes to adapt, and one look at a phone screen "
     "resets it. Tell him to set the scope up, then leave the phone alone. "
     "This is the single cheapest improvement available to him and it costs "
     "nothing but patience."),

    ("alt_az", "Altitude and bearing - how to read everything she tells him",
     lambda c: bool(c['targets']),
     "Two numbers locate anything: how far round the horizon (bearing, 0 is "
     "north, 90 east, 180 south) and how far up (altitude, 0 is the horizon, "
     "90 straight overhead). Every window she gives him is in those terms. "
     "Use tonight's highest target as the worked example."),

    ("fists", "Measuring the sky with your fist",
     lambda c: bool(c['targets']),
     "A fist at arm's length is about 10 degrees, whoever you are - big hands "
     "come with long arms. Straight up is 9 fists. That is how he measured his "
     "own horizon, and how he can find an altitude without any instrument."),

    ("twilight", "Why there are two kinds of dark",
     lambda c: bool(c['dark']['nautical'].get('dusk')),
     "Sunset is not darkness. Nautical twilight ends when the sky is dark "
     "enough for bright things; astronomical twilight ends when it is properly "
     "black. Give him tonight's two times and tell him faint objects before "
     "the second one are wasted effort."),

    ("why_it_moves", "Why nothing stays where you left it",
     lambda c: any(t['minutes'] < 120 for t in c['targets']),
     "The sky turns about 15 degrees an hour because the Earth does. That is "
     "why she gives him a window and not a position - and why a target low in "
     "the west is a now-or-never. Point at tonight's shortest window as proof."),

    ("declination", "Why some things will never be visible from Freetown",
     lambda c: True,
     "An object's declination is its latitude on the sky. From 8 degrees north "
     "the highest anything ever gets is 90 minus the gap between his latitude "
     "and its declination. The foot of the Southern Cross tops out near 18 "
     "degrees here, below his rooflines, so it is not a question of waiting - "
     "it never clears. This is also why his balcony and the beach differ."),

    ("planets_vs_stars", "How to tell a planet from a star without a scope",
     lambda c: _kind(c['targets'], 'planet'),
     "Stars twinkle, planets mostly do not - a star is a point and the air "
     "smears it, a planet is a tiny disc and averages out. Planets also sit "
     "near a line across the sky and move against the stars week by week. "
     "Name tonight's planets and tell him to look for the steadiness."),

    ("magnification", "Where magnification comes from, and why more is not better",
     lambda c: True,
     "Magnification is the scope's focal length divided by the eyepiece's: "
     "520 over 20 is 26x. Changing eyepiece changes power. But the aperture "
     "sets a ceiling of roughly twice the aperture in millimetres, about 124x "
     "for his 62mm, past which he is magnifying blur."),

    ("exit_pupil", "Why his 4mm eyepiece disappoints",
     lambda c: True,
     "Exit pupil is aperture divided by magnification - the width of the beam "
     "leaving the eyepiece. Below about 0.5mm the image dims and he starts "
     "seeing floaters in his own eye. The 4mm gives 0.48mm. Add 3mm of eye "
     "relief and humid coastal air and that eyepiece is the wrong tool, not a "
     "skill problem. Tell him so plainly so he stops blaming himself."),

    ("true_field", "Why some things do not fit in the eyepiece",
     lambda c: _has(c['targets'], 'Pleiades', 'Beehive', 'Double Cluster'),
     "True field is the eyepiece's apparent field divided by magnification - "
     "about 1.9 degrees on his 20mm. The Pleiades are nearly 2 degrees across, "
     "so they do not fit, and that is not a fault. Lower power shows more sky, "
     "which is why big loose clusters want the widest eyepiece he owns."),

    ("seeing_vs_transparency", "Steady air and clear air are different things",
     lambda c: (c['humidity'] or 0) > 80 or 'Harmattan' in (c['season'] or ''),
     "Transparency is how much haze is in the way; seeing is how still the air "
     "is. A night can be perfectly clear and useless because the air is "
     "churning, which is what high power exposes first. On the coast, and "
     "under Harmattan dust, low power on a bright target beats high power on "
     "anything."),

    ("moon_phases", "Why the moon decides what is worth looking at",
     lambda c: (c['moon'] or 0) >= 40,
     "The moon is lit by the sun and we see the lit part at an angle that "
     "changes nightly. A bright moon floods the whole sky and faint things "
     "vanish - which is why she offers clusters and planets tonight and not "
     "nebulae. Also: the best lunar detail is along the terminator, the "
     "day-night line, never at full moon when the light is flat."),

    ("globular", "What a globular cluster actually is",
     lambda c: _has(c['targets'], 'M22', 'Omega Centauri', 'Hercules'),
     "Hundreds of thousands of ancient stars bound into a ball, orbiting out "
     "beyond the galaxy's disc, some of the oldest things he can see. In a "
     "62mm it is a round grey glow that brightens to the middle - not resolved "
     "into stars. Tell him what he is looking at is older than the disc of the "
     "Milky Way."),

    ("nebula", "What a nebula is, and why it is not green in the eyepiece",
     lambda c: _has(c['targets'], 'Orion Nebula', 'Lagoon', 'Carinae'),
     "Gas and dust lit by stars inside it - either a nursery where stars are "
     "forming or the wreck of one that died. The photographs are long "
     "exposures in false colour; his eye sees grey, maybe a hint of green in "
     "Orion. Set that expectation before he looks, not after."),

    ("galaxy", "Why a galaxy looks like a smudge",
     lambda c: _has(c['targets'], 'Andromeda'),
     "Andromeda is a trillion stars two and a half million light years away, "
     "and in a 62mm it is a faint oval haze. Nobody sees spiral arms by eye in "
     "any telescope. What is worth sitting with is the distance: the light "
     "left before there were people."),

    ("averted_vision", "The trick for seeing faint things",
     lambda c: any(t.get('faint') for t in c['targets']),
     "The centre of the eye is poor in the dark; the edge is far more "
     "sensitive. Looking slightly to one side of a faint object makes it "
     "brighter. It feels wrong and it works. Have him try it on tonight's "
     "faintest target."),

    ("saturn_rings", "What to expect of Saturn, honestly",
     lambda c: _has(c['targets'], 'Saturn'),
     "A small sharp oval, not a photograph - but unmistakable, and the moment "
     "most people remember. The rings tilt over the years, so some seasons "
     "show them wide and some nearly edge-on. Start at 26x, find it, then "
     "consider more power only if the air is steady."),

    ("jupiter_moons", "Why Jupiter is different every night",
     lambda c: _has(c['targets'], 'Jupiter'),
     "The four big moons orbit in days, so their arrangement changes "
     "overnight, and sometimes one is missing because it is behind or in front "
     "of the planet. Two grey cloud belts cross the disc. Galileo worked out "
     "that the Earth was not the centre of everything from exactly this sight, "
     "in a worse telescope than his."),

    ("dew", "Why the view fades after an hour",
     lambda c: True,
     "Coastal humidity condenses on the objective and the image softens "
     "without anything obviously going wrong. A dew shield - even a rolled "
     "sheet of card taped to the front - buys him the rest of the evening. "
     "Never wipe the lens."),
]


def pick_lesson(verdict, taught=None):
    """One lesson for tonight, or None. Never repeats what has landed.

    `verdict` is a tonight() result. `taught` is the set of keys already
    covered. Picks the first untaught concept whose own test matches tonight's
    sky, so the teaching follows what he can actually point the tube at.
    """
    taught = set(taught or [])
    targets = verdict.get('targets') or []
    dark = verdict.get('dark') or {}
    wx = verdict.get('weather') or {}
    ctx = {
        'targets': targets,
        'dark': dark,
        'moon': (dark.get('moon') or {}).get('illumination_pct'),
        'humidity': wx.get('mean_humidity_pct'),
        'season': verdict.get('season_note'),
    }
    for key, title, when, body in CURRICULUM:
        if key in taught:
            continue
        try:
            if when(ctx):
                return {'key': key, 'title': title, 'teach': body}
        except Exception:
            continue
    return None


def lessons_remaining(taught=None):
    taught = set(taught or [])
    return [k for k, _t, _w, _b in CURRICULUM if k not in taught]
