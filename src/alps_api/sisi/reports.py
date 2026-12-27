"""SiSi's results as CSV tables and as a self-contained HTML page (the same format as the Java port's Reports)."""

from __future__ import annotations

from ._java import fixed
from .results import CategoryTime, SimulationResult, TimeStats


def subjects_csv(result: SimulationResult) -> str:
    """One row per subject: all times (hours), costs, chances and whether the times are known."""
    header = ["subject", "simulated", "activeKnown", "responsesKnown", "firstSendsKnown"]
    for t in ("active", "waiting", "untilActivation", "billed", "vsmMain", "vsmSecondary", "vsmWaiting"):
        header += [t + "MeanH", t + "SdH", t + "MinH", t + "MaxH"]
    header += ["costMean", "costMin", "costMax", "sumOfEndStateChances", "category"]
    lines = [";".join(header)]
    for s in result.subjects:
        row = [_csv(s.name), _bool(s.simulated), _bool(s.active_duration.known), _bool(s.response_paths_known),
               _bool(s.first_send_paths_known)]
        for t in (s.active_duration, s.waiting_duration, s.waiting_until_activation, s.billed_duration,
                  s.vsm_main_processing, s.vsm_secondary_processing, s.vsm_waiting):
            row += [_hours(t.mean_nanos), _hours(t.standard_deviation_nanos), _hours(t.min_nanos),
                    _hours(t.max_nanos)]
        row += [_number(s.costs.mean), _number(s.costs.min), _number(s.costs.max),
                _number(s.sum_of_end_state_chances), _csv(s.category)]
        lines.append(";".join(row))
    return "\n".join(lines) + "\n"


def end_states_csv(result: SimulationResult) -> str:
    """One row per end state of each subject with its chance."""
    lines = ["subject;endState;chance"]
    for s in result.subjects:
        for state, chance in sorted(s.end_state_chances.items()):
            lines.append(f"{_csv(s.name)};{_csv(state)};{_number(chance)}")
    return "\n".join(lines) + "\n"


def findings_csv(result: SimulationResult) -> str:
    """One row per finding of the model check."""
    lines = ["section;severity;subject;element;message"]
    for f in result.findings:
        lines.append(f"{f.section.name};{f.severity.name};{_csv(f.subject)};{_csv(f.element_iri)};{_csv(f.message)}")
    return "\n".join(lines) + "\n"


def html(result: SimulationResult, title: str) -> str:
    """A self-contained HTML page: overview, subjects, value stream summary, categories and the model check."""
    out = ['<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>', _esc(title),
           "</title>\n<style>body{font-family:system-ui,sans-serif;margin:2rem;color:#222;max-width:1200px}",
           "table{border-collapse:collapse;margin:.5rem 0 1.5rem}",
           "th,td{border:1px solid #ccc;padding:.25rem .5rem;text-align:right}",
           "th{background:#f2f2f2}td.l,th.l{text-align:left}",
           ".unknown{color:#a60}.ERROR{color:#b00}.WARNING{color:#a60}.NOTE{color:#555}",
           "</style></head><body>\n", "<h1>", _esc(title), "</h1>\n"]
    st = result.settings
    out.append(f"<p>SiSi (SimpleSim) for Python. Recursion depth {st.max_recursion_depth}, min/max at"
               f" {st.sigmas_for_min_max} sigmas, {'absolute' if st.use_absolute_min_max else 'weighted'} min/max."
               ' Times in hours; <span class="unknown">orange</span> times are not fully known.</p>\n')
    out.append('<h2>Subjects</h2>\n<table><tr><th class="l">Subject</th><th>Active (mean)</th><th>sd</th>'
               "<th>min</th><th>max</th><th>Waiting</th><th>Until activation</th><th>Billed</th>"
               "<th>Costs</th><th>End state chances</th></tr>\n")
    for s in result.subjects:
        out.append(f'<tr><td class="l">{_esc(s.name)}</td>')
        if not s.simulated:
            out.append('<td colspan="9" class="l">not simulated (see the model check)</td></tr>\n')
            continue
        a = s.active_duration
        cls = "" if a.known else ' class="unknown"'
        for v in (a.mean_nanos, a.standard_deviation_nanos, a.min_nanos, a.max_nanos):
            out.append(f"<td{cls}>{_hours(v)}</td>")
        out += [_cell(s.waiting_duration), _cell(s.waiting_until_activation), _cell(s.billed_duration)]
        out.append(f"<td>{_number(s.costs.mean)}</td><td>{_percent(s.sum_of_end_state_chances)}</td></tr>\n")
    out.append("</table>\n")
    for s in result.subjects:
        if not s.simulated:
            continue
        out.append(f'<h3>{_esc(s.name)}</h3>\n<table><tr><th class="l">Time</th><th>mean</th><th>sd</th>'
                   "<th>min</th><th>max</th></tr>\n")
        for label, t in (("Overall active time", s.active_duration), ("Inactive/waiting time", s.waiting_duration),
                         ("Time until first activation", s.waiting_until_activation),
                         ("Billed time", s.billed_duration), ("VSM main processing time", s.vsm_main_processing),
                         ("VSM secondary processing time", s.vsm_secondary_processing),
                         ("VSM internal waiting time", s.vsm_waiting)):
            out.append(_row(label, t))
        out.append('</table>\n<table><tr><th class="l">End state</th><th>Chance</th></tr>\n')
        for state, chance in sorted(s.end_state_chances.items()):
            out.append(f'<tr><td class="l">{_esc(state)}</td><td>{_percent(chance)}</td></tr>\n')
        out.append("</table>\n")
        if s.category_times:
            out.append(_categories(s.category_times))
    v = result.value_stream
    if v is not None:
        out.append('<h2>Value stream summary</h2>\n<table><tr><th class="l">Time</th><th>mean</th><th>min</th>'
                   "<th>max</th></tr>\n")
        for label, t in (("Message transmission (all messages)", v.message_transmission),
                         ("Main processing (all subjects)", v.main_processing),
                         ("Secondary processing (all subjects)", v.secondary_processing),
                         ("Waiting (all subjects)", v.waiting)):
            out.append(f'<tr><td class="l">{_esc(label)}</td><td>{_hours(t.mean_nanos)}</td>'
                       f"<td>{_hours(t.min_nanos)}</td><td>{_hours(t.max_nanos)}</td></tr>\n")
        for label, nanos in (("Conveyance (internal)", v.conveyance_internal),
                             ("Conveyance (external)", v.conveyance_external),
                             ("Information flow (internal)", v.information_flow_internal),
                             ("Information flow (external)", v.information_flow_external)):
            out.append(f'<tr><td class="l">{label}</td><td>{_hours(nanos)}</td><td></td><td></td></tr>\n')
        out.append("</table>\n")
        if v.process_categories:
            out.append("<h3>Element categories of the process</h3>\n" + _categories(v.process_categories))
        if v.message_categories:
            out.append('<h3>Message categories</h3>\n<table><tr><th class="l">Category</th><th>Messages</th>'
                       "<th>Transmission (mean)</th></tr>\n")
            for m in v.message_categories:
                out.append(f'<tr><td class="l">{_esc(m.name)}</td><td>{m.messages}</td>'
                           f"<td>{_hours(m.time.mean_nanos)}</td></tr>\n")
            out.append("</table>\n")
    out.append(f'<h2>Model check ({len(result.findings)})</h2>\n<table><tr><th class="l">Severity</th>'
               '<th class="l">Subject</th><th class="l">Finding</th></tr>\n')
    for f in result.findings:
        out.append(f'<tr class="{f.severity.name}"><td class="l">{f.severity.name}</td><td class="l">'
                   f'{_esc(f.subject)}</td><td class="l">{_esc(f.message)}</td></tr>\n')
    out.append("</table>\n</body></html>\n")
    return "".join(out)


def _categories(categories: tuple[CategoryTime, ...]) -> str:
    out = ['<table><tr><th class="l">Category</th><th>Total (mean)</th><th>Do states</th><th>Send states</th>'
           "<th>Receive states</th></tr>\n"]
    for c in categories:
        out.append(f'<tr><td class="l">{_esc(c.name)}</td><td>{_hours(c.total.mean_nanos)}</td>'
                   f"<td>{_hours(c.do_states.mean_nanos)}</td><td>{_hours(c.send_states.mean_nanos)}</td>"
                   f"<td>{_hours(c.receive_states.mean_nanos)}</td></tr>\n")
    out.append("</table>\n")
    return "".join(out)


def _row(label: str, t: TimeStats) -> str:
    cls = "" if t.known else ' class="unknown"'
    cells = "".join(f"<td{cls}>{_hours(v)}</td>" for v in (t.mean_nanos, t.standard_deviation_nanos, t.min_nanos,
                                                           t.max_nanos))
    return f'<tr><td class="l">{_esc(label)}</td>{cells}</tr>\n'


def _cell(t: TimeStats) -> str:
    return f"<td{'' if t.known else ' class=' + chr(34) + 'unknown' + chr(34)}>{_hours(t.mean_nanos)}</td>"


def _hours(nanos: int) -> str:
    return fixed(nanos / 3_600_000_000_000, 2)


def _number(v: float) -> str:
    return fixed(v, 4)


def _percent(v: float) -> str:
    return fixed(v * 100, 1) + "%"


def _bool(b: bool) -> str:
    return "true" if b else "false"


def _csv(s: str | None) -> str:
    if not s:
        return ""
    if s[0] in "=+-@\t\r":  # a spreadsheet would run such a text as a formula; the apostrophe makes it a text
        s = "'" + s
    if any(c in s for c in ';"\n\r'):
        return '"' + s.replace('"', '""') + '"'
    return s


def _esc(s: str | None) -> str:
    if s is None:
        return ""
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
