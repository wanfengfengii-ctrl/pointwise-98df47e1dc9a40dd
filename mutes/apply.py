"""Director-facing mute submission and lookup orchestration."""
from mutes.records import (applied_body, denied_error, mark_applied, mark_denied,
                          parameters_of, pending_body, read_applied_for_show,
                          read_request, reserve_pending, resolve_targets)
from program.release import read_released_show
from radio_http import APIError, PeerUnavailable, identifier, integer, request_json


def _push_ruling(air_url, released, source, start, end, request, targets):
    window = released.schedule.window
    payload = {
        'show': released.show,
        'request': request,
        'source': source,
        'start': start,
        'end': end,
        'window_start': window.start,
        'window_end': window.end,
        'targets': [{'beat': beat, 'position': position} for beat, position in targets],
    }
    return request_json(air_url, '/internal/mutes', payload)


def _reconcile_from_air(db, air_url, row):
    """Fetch an already-effective air ruling and persist it locally.

    Read-only with respect to playback.  Returns the refreshed row when the
    same request is now applied, otherwise ``None``.
    """
    try:
        status, payload = request_json(air_url, f"/internal/mutes/{row['show']}")
    except PeerUnavailable:
        return None
    if status != 200 or payload.get('status') != 'applied':
        return None
    if payload.get('request') != row['request']:
        return None
    muted = payload.get('muted') or {}
    return mark_applied(db, row['show'], row['request'],
                        payload.get('aired') or [],
                        muted.get('start'), muted.get('end'))


def submit_mute(db, air_url, payload):
    show = identifier(payload.get('show'), 'show')
    request = identifier(payload.get('request'), 'request')
    source = identifier(payload.get('source'), 'source')
    start = integer(payload.get('start'), 'start')
    end = integer(payload.get('end'), 'end')

    released = read_released_show(db, show)
    if released is None:
        raise APIError(404, 'released program not found')

    row = read_request(db, show, request)
    if row is not None and parameters_of(row) != (source, start, end):
        raise APIError(409, 'mute request number already binds different parameters')

    if row is None and read_applied_for_show(db, show) is not None:
        raise APIError(409, 'this show already has an effective mute under another request')

    # Valid for both new applications and same-parameter continuations.
    targets = resolve_targets(released, source, start, end)

    if row is not None:
        if row['state'] == 'applied':
            return 200, applied_body(row)
        if row['state'] == 'denied':
            raise denied_error(row)
    else:
        row = reserve_pending(db, show, request, source, start, end)
        if row['state'] == 'applied':
            return 200, applied_body(row)
        if row['state'] == 'denied':
            raise denied_error(row)

    try:
        status, response = _push_ruling(air_url, released, source, start, end,
                                        request, targets)
    except PeerUnavailable:
        return 202, pending_body(row)

    if status == 200 and response.get('status') == 'applied':
        muted = response.get('muted') or {}
        row = mark_applied(db, show, request, response.get('aired') or [],
                           muted.get('start'), muted.get('end'))
        return 200, applied_body(row)

    if status == 409 and response.get('outcome') == 'all_aired':
        row = mark_denied(db, show, request, 'all_aired')
        raise denied_error(row)

    if status == 409 and response.get('outcome') == 'conflict':
        row = mark_denied(db, show, request, 'conflict')
        raise denied_error(row)

    # Air gave an unexpected/transient answer: keep the registration pending so
    # the original number can continue the application.
    return 202, pending_body(row)


def lookup_mute(db, air_url, show_value, request_value):
    show = identifier(show_value, 'show')
    request = identifier(request_value, 'request')
    row = read_request(db, show, request)
    if row is None:
        raise APIError(404, 'mute request not found')

    if row['state'] == 'applied':
        return 200, applied_body(row)
    if row['state'] == 'denied':
        raise denied_error(row)

    refreshed = _reconcile_from_air(db, air_url, row)
    if refreshed is not None:
        return 200, applied_body(refreshed)
    return 202, pending_body(row)
