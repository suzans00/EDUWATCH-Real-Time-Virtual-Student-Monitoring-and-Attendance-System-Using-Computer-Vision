"""
Professional PDF reports (fpdf2) with filters by class, student, teacher and date range.

  classroom_report   one class: summary, classroom matrix, student activity matrix, daily heatmap,
                     distraction matrix (latest meeting), audio analysis, baseline vs actual,
                     recording history, date-wise summary
  student_report     one student in one class: meeting-by-meeting observations, daily attentive
                     chart, comparison with the class, alerts
  teacher_report     one instructor: every class and meeting, speaking time, recordings, room camera use

Every page has the same header (report name, filters) and footer (generation time, page x of y).
Observed values and AI estimates are labelled separately.
"""
from datetime import datetime
from pathlib import Path

from flask import current_app
from fpdf import FPDF

from . import activity, db
from .reports import _latin

NAVY = (15, 44, 89)


class ReportPDF(FPDF):
    def __init__(self, title, subtitle, orientation='L'):
        super().__init__(orientation=orientation, unit='mm', format='A4')
        self.title_text, self.subtitle = title, subtitle
        self.generated = datetime.now()
        self.alias_nb_pages()
        self.set_auto_page_break(True, 14)
        self.set_margins(10, 22, 10)

    def header(self):
        self.set_fill_color(*NAVY)
        self.rect(0, 0, self.w, 15, 'F')
        self.set_xy(10, 3.5)
        self.set_text_color(255, 255, 255)
        self.set_font('Helvetica', 'B', 12)
        self.cell(self.w / 2, 8, _latin(f'EDUWatch - {self.title_text}'))
        self.set_font('Helvetica', '', 8.5)
        self.set_xy(self.w / 2, 3.5)
        self.cell(self.w / 2 - 10, 8, _latin(self.subtitle), align='R')
        self.set_text_color(20, 20, 20)
        self.set_y(20)

    def footer(self):
        self.set_y(-10)
        self.set_font('Helvetica', '', 7.5)
        self.set_text_color(110, 110, 110)
        self.cell(0, 5, _latin(f'Generated {self.generated:%Y-%m-%d %H:%M:%S} by EDUWatch | Observed = measured directly; '
                               f'AI estimate = vision-engine classification of 3-second windows | Page {self.page_no()}/{{nb}}'),
                  align='C')
        self.set_text_color(20, 20, 20)

    # ------------------------------------------------------------------ building blocks
    def h1(self, text):
        self.set_font('Helvetica', 'B', 15)
        self.cell(0, 8, _latin(text), new_x='LMARGIN', new_y='NEXT')

    def h2(self, text, note=None):
        if self.get_y() > self.h - 40:
            self.add_page()
        self.ln(2)
        self.set_font('Helvetica', 'B', 11.5)
        self.set_text_color(*NAVY)
        self.cell(0, 7, _latin(text), new_x='LMARGIN', new_y='NEXT')
        self.set_text_color(20, 20, 20)
        if note:
            self.set_font('Helvetica', 'I', 8)
            self.set_text_color(90, 90, 90)
            self.multi_cell(0, 4, _latin(note), new_x='LMARGIN', new_y='NEXT')
            self.set_text_color(20, 20, 20)
        self.ln(1)

    def kv(self, pairs, label_w=34):
        for k, v in pairs:
            self.set_font('Helvetica', 'B', 9.5)
            self.cell(label_w, 5.5, _latin(k))
            self.set_font('Helvetica', '', 9.5)
            self.cell(0, 5.5, _latin(v), new_x='LMARGIN', new_y='NEXT')

    def cards(self, items):
        w = (self.w - 20) / len(items)
        y = self.get_y()
        for i, (label, value) in enumerate(items):
            x = 10 + i * w
            self.set_fill_color(238, 243, 250)
            self.rect(x + 1, y, w - 2, 15, 'F')
            self.set_xy(x + 1, y + 1.8)
            self.set_font('Helvetica', 'B', 12.5)
            self.cell(w - 2, 6, _latin(value), align='C')
            self.set_xy(x + 1, y + 8.5)
            self.set_font('Helvetica', '', 7.5)
            self.cell(w - 2, 5, _latin(label), align='C')
        self.set_xy(10, y + 18)

    def table(self, cols, rows, heat_cols=(), font=7.8, row_h=5.6, group=None):
        """cols: [(title, width, align)], rows: lists of values. heat_cols: indexes coloured 0–100."""
        if group:
            self.set_font('Helvetica', 'B', 7)
            for title, width, colour in group:
                self.set_fill_color(*colour)
                self.cell(width, 5, _latin(title), fill=True, align='C')
            self.ln(5)
        self._head(cols)
        self.set_font('Helvetica', '', font)
        for i, r in enumerate(rows):
            if self.get_y() > self.h - 18:
                self.add_page()
                self._head(cols)
                self.set_font('Helvetica', '', font)
            for j, ((_, width, align), v) in enumerate(zip(cols, r)):
                fill = False
                if j in heat_cols and isinstance(v, (int, float)):
                    self.set_fill_color(*heat_rgb(v))
                    fill = True
                elif i % 2 == 1:
                    self.set_fill_color(247, 249, 252)
                    fill = True
                text = '-' if v is None else (f'{v:.1f}' if isinstance(v, float) else str(v))
                self.cell(width, row_h, _latin(text)[:60], fill=fill, align=align)
            self.ln(row_h)
        if not rows:
            self.set_font('Helvetica', 'I', 8.5)
            self.cell(0, 6, 'No data for this selection.', new_x='LMARGIN', new_y='NEXT')

    def _head(self, cols):
        self.set_font('Helvetica', 'B', 7.6)
        self.set_fill_color(*NAVY)
        self.set_text_color(255, 255, 255)
        for title, width, align in cols:
            self.cell(width, 6, _latin(title), fill=True, align=align)
        self.ln(6)
        self.set_text_color(20, 20, 20)

    def bar_chart(self, labels, values, height=36, colour=(29, 95, 191), suffix='%', max_value=100):
        if not values:
            return
        if self.get_y() > self.h - height - 20:
            self.add_page()
        top = self.get_y() + 2
        left, width = 22, self.w - 34
        self.set_draw_color(205, 210, 220)
        self.set_font('Helvetica', '', 6.5)
        for v in (0, 50, 100):
            yy = top + height - height * v / 100
            self.line(left, yy, left + width, yy)
            self.text(11, yy + 1, f'{int(max_value * v / 100)}{suffix}')
        n = len(values)
        bw = width / n
        for i, (lab, v) in enumerate(zip(labels, values)):
            h = height * min(1.0, float(v or 0) / max_value) if max_value else 0
            self.set_fill_color(*colour)
            self.rect(left + i * bw + bw * 0.15, top + height - h, bw * 0.7, h, 'F')
            if n <= 24 or i % max(1, n // 16) == 0:
                self.text(left + i * bw + bw * 0.05, top + height + 4, _latin(str(lab))[:10])
        self.set_y(top + height + 7)

    def state_matrix(self, dm):
        """Distraction matrix: students x time bins, coloured by state."""
        cols = dm['columns']
        if not cols:
            self.set_font('Helvetica', 'I', 8.5)
            self.cell(0, 6, 'No analysed data for this meeting.', new_x='LMARGIN', new_y='NEXT')
            return
        name_w = 48
        cw = min(4.5, (self.w - 20 - name_w - 14) / len(cols))
        colours = {'present': (47, 174, 110), 'attentive': (47, 174, 110), 'distracted': (240, 160, 32), 'sleeping': (149, 102, 216),
                   'absent': (224, 70, 86), 'unknown': (184, 192, 204), 'none': (238, 240, 243)}
        self.set_font('Helvetica', '', 5.5)
        x0 = 10 + name_w
        y = self.get_y()
        for i, c in enumerate(cols):
            if len(cols) <= 30 or i % max(1, len(cols) // 15) == 0:
                self.text(x0 + i * cw, y + 2.5, c)
        self.set_y(y + 4)
        for r in dm['rows'] + [{'name': f"{x['name']} (room)", 'roll_no': '', 'cells': x['cells']} for x in dm['room_rows']]:
            if self.get_y() > self.h - 18:
                self.add_page()
            y = self.get_y()
            self.set_font('Helvetica', '', 7)
            self.cell(name_w, 4, _latin(f"{r.get('roll_no') or ''} {r['name']}")[:34])
            for i, c in enumerate(r['cells']):
                self.set_fill_color(*colours.get(c['state'], (238, 240, 243)))
                self.rect(x0 + i * cw + 0.2, y + 0.3, cw - 0.4, 3.4, 'F')
            if 'problems' in r:
                self.text(x0 + len(cols) * cw + 2, y + 3, str(r['problems']))
            self.set_y(y + 4)
        self.ln(1.5)
        self.set_font('Helvetica', '', 7)
        x = 10
        for label, key in (('Following', 'present'), ('Looking away/phone', 'distracted'), ('Eyes closed', 'sleeping'),
                           ('Not on camera', 'absent'), ('Face not visible', 'unknown'), ('No picture', 'none')):
            self.set_fill_color(*colours[key])
            self.rect(x, self.get_y() + 0.8, 3, 3, 'F')
            self.text(x + 4, self.get_y() + 3.3, label)
            x += 30
        self.ln(6)
        self.set_font('Helvetica', 'I', 7.5)
        self.multi_cell(0, 4, _latin(f"Each row is a student and each square is {dm['bin_minutes']} minute(s) of the lesson, coloured by what the "
                                     'camera saw most often in that time. The number at the end of a row counts the squares where the student '
                                     'was looking away, using a phone or had their eyes closed.'), new_x='LMARGIN', new_y='NEXT')


def heat_rgb(v):
    """0 → soft red, 50 → soft yellow, 100 → soft green."""
    v = max(0.0, min(100.0, float(v)))
    if v < 50:
        t = v / 50
        return (int(250 - 5 * t), int(215 + 30 * t), int(215 - 10 * t))
    t = (v - 50) / 50
    return (int(245 - 70 * t), int(245 - 15 * t), int(205 + 5 * t))


def _out(pdf, kind, name, instructor_id):
    path = Path(current_app.config['REPORTS_DIR']) / f"{name}-{datetime.now():%Y%m%d-%H%M%S}.pdf"
    pdf.output(str(path))
    db.execute('INSERT INTO reports (instructor_id, session_id, type, file_path) VALUES (%s, NULL, %s, %s)',
               (instructor_id, kind, path.name))
    db.log('report', f'{kind} generated', user_id=instructor_id)
    return path


def _fmt_range(d_from, d_to):
    return f'{d_from:%d %b %Y} - {d_to:%d %b %Y}'


# ============================================================================ classroom report
def classroom_report(team_id, d_from, d_to, instructor_id):
    t = db.one("""SELECT t.*, u.name AS instructor FROM teams t JOIN users u ON u.user_id = t.owner_id WHERE t.team_id = %s""", (team_id,))
    pdf = ReportPDF('Classroom Activity Report', f"{t['name']} | {_fmt_range(d_from, d_to)}")
    pdf.add_page()
    pdf.h1(f"{t['name']} - classroom activity")
    classroom = activity.classroom_matrix(team_id, d_from, d_to)
    sm = activity.student_matrix(team_id, d_from, d_to)
    cmp = activity.baseline_compare(team_id, d_from, d_to)
    pdf.kv([('Class', f"{t['name']} (room ID {t['code']})"), ('Instructor', t['instructor']), ('Period', _fmt_range(d_from, d_to)),
            ('Meetings', str(len(classroom))), ('Students', str(len(sm['rows'])))])
    pdf.ln(2)
    agg = activity._aggregate([m for m in classroom]) if classroom else {}
    pdf.cards([('Meetings', len(classroom)), ('Attentive (AI)', f"{agg.get('attentive_pct') or '-'}%"),
               ('Teacher talk', f"{agg.get('teacher_talk_pct') or '-'}%"), ('Student talk', f"{agg.get('student_talk_pct') or '-'}%"),
               ('Participation /student-h', agg.get('participation_hour') or '-'), ('Activity index', cmp['index'] or '-')])

    pdf.h2('Date-wise summary (one row per meeting)', 'Attended = students with attendance status present. Talk shares come from the '
           'audio module (teacher device vs student devices and the room microphone).')
    pdf.table([('Date', 28, 'L'), ('Meeting', 62, 'L'), ('Attended', 18, 'R'), ('Attentive %', 20, 'R'), ('Distracted %', 21, 'R'),
               ('Sleeping %', 19, 'R'), ('Teacher talk %', 23, 'R'), ('Student talk %', 23, 'R'), ('Particip./h', 19, 'R'),
               ('Distract./h', 19, 'R'), ('Room people', 20, 'R')],
              [[m['date'].strftime('%Y-%m-%d %H:%M'), m['title'][:40], f"{m['attended']}/{m['enrolled']}", m['attentive_pct'],
                m['distracted_pct'], m['sleeping_pct'], m['teacher_talk_pct'], m['student_talk_pct'], m['participation_hour'],
                m['distraction_hour'], m['room_detected']] for m in classroom], heat_cols=(3,))

    pdf.add_page()
    pdf.h2('Student activity matrix', 'Observed: minutes on camera, speaking seconds, chat, raised hands, poll answers, screen shares. '
           'AI estimate: share of analysed windows in each state, average attention score, distraction events.')
    pdf.table([('Roll', 18, 'L'), ('Student', 44, 'L'), ('Min', 13, 'R'), ('Speak s', 15, 'R'), ('Chat', 11, 'R'), ('Hands', 12, 'R'),
               ('Polls', 11, 'R'), ('Shares', 13, 'R'), ('Part./h', 14, 'R'), ('Attentive %', 20, 'R'), ('Distr. %', 15, 'R'),
               ('Sleep %', 14, 'R'), ('Absent %', 15, 'R'), ('Attention', 17, 'R'), ('Distr. ev.', 16, 'R'), ('Trend', 14, 'R')],
              [[r['roll_no'], r['name'][:28], r['minutes'], r['speaking_seconds'], r['chat'], r['hand'], r['poll_vote'], r['screen_share'],
                r['participation_hour'], r['attentive_pct'], r['distracted_pct'], r['sleeping_pct'], r['absent_pct'], r['attention'],
                r['distraction_events'], r['trend']] for r in sm['rows']], heat_cols=(9, 13),
              group=[('', 62, (255, 255, 255)), ('OBSERVED', 89, (227, 239, 253)), ('AI ESTIMATE', 111, (239, 228, 251))])

    pm = activity.period_matrix(team_id, d_from, d_to, 'day')
    if pm['periods']:
        pdf.h2('Daily attentive windows (%) - class average')
        pdf.bar_chart([p[5:] for p in pm['periods']], [v or 0 for v in pm['totals']])
        cols = [('Student', 50, 'L')] + [(p[5:], max(9, min(16, (pdf.w - 80) / len(pm['periods']))), 'R') for p in pm['periods'][:24]] + [('Avg', 14, 'R')]
        pdf.h2('Daily activity matrix (attentive %)')
        pdf.table(cols, [[r['name'][:30]] + r['cells'][:24] + [r['average']] for r in pm['rows']],
                  heat_cols=tuple(range(1, len(cols))), font=7)

    if classroom:
        last = classroom[-1]
        pdf.add_page()
        pdf.h2(f"Distraction matrix - latest meeting: {last['title']} ({last['date']:%Y-%m-%d %H:%M})")
        pdf.state_matrix(activity.distraction_matrix(last['session_id']))

    pdf.h2('Audio analysis', 'Speaking time is measured on each device from sound levels only (no audio is stored). Teacher = instructor '
           'device; students = student devices plus room-microphone speech while the instructor was silent.')
    pdf.table([('Date', 30, 'L'), ('Meeting', 70, 'L'), ('Teacher s', 22, 'R'), ('Students s', 22, 'R'), ('Teacher %', 20, 'R'),
               ('Student %', 20, 'R'), ('Noise s', 20, 'R'), ('Loud s', 18, 'R')],
              [[m['date'].strftime('%Y-%m-%d %H:%M'), m['title'][:44], m['teacher_seconds'], m['student_seconds'], m['teacher_talk_pct'],
                m['student_talk_pct'], m['noise_seconds'], m['loud_seconds']] for m in classroom])

    pdf.h2('Baseline vs actual', 'Deviation % = (actual - baseline) / baseline x 100. Index = sum(weight x min(actual/baseline, 1.5)) / '
           'sum(weight) x 100 (distraction uses baseline/actual). The index describes observed activity, not learning.')
    pdf.table([('Indicator', 80, 'L'), ('Baseline', 22, 'R'), ('Actual', 22, 'R'), ('Deviation %', 24, 'R'), ('History avg', 24, 'R'),
               ('vs history %', 24, 'R'), ('Weight', 16, 'R')],
              [[r['label'], r['baseline'], r['actual'], r['deviation'], r['history'], r['history_deviation'], r['weight']] for r in cmp['rows']])
    pdf.set_font('Helvetica', 'B', 10)
    pdf.cell(0, 7, _latin(f"Classroom activity index: {cmp['index'] if cmp['index'] is not None else '-'}"), new_x='LMARGIN', new_y='NEXT')

    recs = db.query("""SELECT * FROM recordings WHERE team_id = %s AND DATE(started_at) BETWEEN %s AND %s ORDER BY started_at""",
                    (team_id, d_from, d_to))
    pdf.h2('Recording history')
    pdf.table([('Started', 32, 'L'), ('Title', 80, 'L'), ('Duration', 20, 'R'), ('Size MB', 18, 'R'), ('Status', 24, 'L'),
               ('Shared', 16, 'L'), ('Keeps until', 24, 'L')],
              [[r['started_at'].strftime('%Y-%m-%d %H:%M'), r['title'][:50], f"{r['duration_seconds'] // 60}:{r['duration_seconds'] % 60:02d}",
                round(r['size_bytes'] / 1048576, 1), r['status'], 'yes' if r['shared_with_team'] else 'no', str(r['retention_until'] or '-')]
               for r in recs])
    return _out(pdf, 'classroom_pdf', f"class-{t['code']}", instructor_id)


# ============================================================================ student report
def student_report(team_id, student_id, d_from, d_to, instructor_id):
    t = db.one('SELECT * FROM teams WHERE team_id = %s', (team_id,))
    s = db.one("""SELECT u.name, u.email, st.roll_no, st.face_registered FROM users u JOIN students st ON st.student_id = u.user_id
                  WHERE u.user_id = %s""", (student_id,))
    pdf = ReportPDF('Student Activity Report', f"{s['name']} | {t['name']} | {_fmt_range(d_from, d_to)}", orientation='P')
    pdf.add_page()
    pdf.h1(f"{s['name']} ({s['roll_no']})")
    pdf.kv([('Class', t['name']), ('Period', _fmt_range(d_from, d_to)), ('Email', s['email']),
            ('Face registered', 'yes' if s['face_registered'] else 'no')])
    sm = activity.student_matrix(team_id, d_from, d_to)
    me = next((r for r in sm['rows'] if r['student_id'] == student_id), None)
    known = [r['attentive_pct'] for r in sm['rows'] if r['attentive_pct'] is not None]
    class_avg = round(sum(known) / len(known), 1) if known else None
    pdf.ln(2)
    if me:
        pdf.cards([('Meetings', me['sessions']), ('Minutes', me['minutes']), ('Attentive (AI)', f"{me['attentive_pct'] or '-'}%"),
                   ('Class avg attentive', f"{class_avg or '-'}%"), ('Participation', me['participation'])])
    rows = []
    for ss in activity._sessions(team_id, d_from, d_to):
        e = db.one("""SELECT COUNT(*) w, SUM(status='present') p, SUM(status='distracted') d, SUM(status='sleeping') sl,
                             SUM(status='absent') a, AVG(attention_score) att FROM engagement_records WHERE session_id = %s AND student_id = %s""",
                   (ss['session_id'], student_id))
        a = db.one('SELECT attendance_percentage, status, face_verified FROM attendance WHERE session_id = %s AND student_id = %s',
                   (ss['session_id'], student_id))
        sp = db.one("SELECT SUM(speech_seconds) s FROM audio_stats WHERE session_id = %s AND user_id = %s AND source = 'student'",
                    (ss['session_id'], student_id))
        ev = db.one(f"""SELECT COUNT(*) n FROM activity_events WHERE session_id = %s AND user_id = %s
                        AND type IN {tuple(activity.PARTICIPATION)}""", (ss['session_id'], student_id))
        w = int(e['w'] or 0)
        rows.append([(ss['start_time'] or ss['created_at']).strftime('%Y-%m-%d'), ss['title'][:30],
                     a['status'] if a else '-', float(a['attendance_percentage']) if a else None,
                     activity.pct(e['p'] or 0, w), activity.pct(e['d'] or 0, w), activity.pct(e['sl'] or 0, w),
                     round(float(sp['s'] or 0), 1), int(ev['n'] or 0), 'yes' if a and a['face_verified'] else 'no'])
    pdf.h2('Meeting by meeting', 'Attendance % = time the face was seen / meeting length (observed). Attentive/distracted/sleeping = '
           'share of analysed windows (AI estimate). Speaking s and participation are observed.')
    pdf.table([('Date', 20, 'L'), ('Meeting', 44, 'L'), ('Status', 15, 'L'), ('Attend. %', 16, 'R'), ('Attentive %', 18, 'R'),
               ('Distr. %', 14, 'R'), ('Sleep %', 14, 'R'), ('Speak s', 14, 'R'), ('Particip.', 14, 'R'), ('Face', 11, 'L')],
              rows, heat_cols=(3, 4))
    pm = activity.period_matrix(team_id, d_from, d_to, 'day')
    mine = next((r for r in pm['rows'] if r['roll_no'] == s['roll_no']), None)
    if mine and pm['periods']:
        pdf.h2('Attentive windows per day (%)')
        pdf.bar_chart([p[5:] for p in pm['periods']], [v or 0 for v in mine['cells']])
    alerts = db.query("""SELECT al.created_at, al.type, al.severity, al.message FROM alerts al JOIN sessions s ON s.session_id = al.session_id
                          WHERE al.student_id = %s AND s.team_id = %s AND DATE(al.created_at) BETWEEN %s AND %s ORDER BY al.created_at""",
                       (student_id, team_id, d_from, d_to))
    pdf.h2(f'Alerts ({len(alerts)})')
    pdf.table([('Time', 32, 'L'), ('Type', 30, 'L'), ('Severity', 18, 'L'), ('Message', 110, 'L')],
              [[a['created_at'].strftime('%Y-%m-%d %H:%M'), a['type'].replace('_', ' '), a['severity'], a['message'][:70]] for a in alerts[:300]])
    pdf.ln(2)
    pdf.set_font('Helvetica', 'I', 8)
    pdf.multi_cell(0, 4, _latin('Note: eye direction, stillness or speaking time are observations of behaviour in front of the camera. '
                                'They are not measures of learning, understanding or intelligence and should be read together with the '
                                "instructor's own judgement."))
    return _out(pdf, 'student_pdf', f"student-{s['roll_no']}", instructor_id)


# ============================================================================ teacher report
def teacher_report(instructor_id, d_from, d_to):
    u = db.one("""SELECT u.name, u.email, i.department FROM users u JOIN instructors i ON i.instructor_id = u.user_id
                  WHERE u.user_id = %s""", (instructor_id,))
    pdf = ReportPDF('Teacher Activity Report', f"{u['name']} | {_fmt_range(d_from, d_to)}")
    pdf.add_page()
    pdf.h1(f"{u['name']} - teaching activity")
    pdf.kv([('Instructor', u['name'] + (f" ({u['department']})" if u['department'] else '')), ('Email', u['email']),
            ('Period', _fmt_range(d_from, d_to))])
    teams = db.query('SELECT * FROM teams WHERE owner_id = %s ORDER BY name', (instructor_id,))
    team_rows, meeting_rows, all_metrics = [], [], []
    for t in teams:
        ms = activity.classroom_matrix(t['team_id'], d_from, d_to)
        all_metrics += ms
        agg = activity._aggregate(ms)
        minutes = 0
        for m in ms:
            s = db.one('SELECT start_time, end_time FROM sessions WHERE session_id = %s', (m['session_id'],))
            if s['start_time']:
                minutes += int(((s['end_time'] or datetime.now()) - s['start_time']).total_seconds() // 60)
            meeting_rows.append([m['date'].strftime('%Y-%m-%d %H:%M'), t['name'][:24], m['title'][:34], f"{m['attended']}/{m['enrolled']}",
                                 m['attentive_pct'], m['teacher_talk_pct'], m['student_talk_pct'], m['teacher_seconds'],
                                 m['participation_hour'], m['room_detected']])
        team_rows.append([t['name'][:34], len(ms), minutes, agg.get('attentive_pct'), agg.get('teacher_talk_pct'),
                          agg.get('student_talk_pct'), agg.get('participation_hour'), agg.get('distraction_hour')])
    agg = activity._aggregate(all_metrics)
    pdf.ln(2)
    pdf.cards([('Classes', len(teams)), ('Meetings', len(all_metrics)), ('Attentive (AI)', f"{agg.get('attentive_pct') or '-'}%"),
               ('Teacher talk', f"{agg.get('teacher_talk_pct') or '-'}%"), ('Student talk', f"{agg.get('student_talk_pct') or '-'}%")])
    pdf.h2('Classes')
    pdf.table([('Class', 70, 'L'), ('Meetings', 20, 'R'), ('Minutes', 20, 'R'), ('Attentive %', 24, 'R'), ('Teacher talk %', 26, 'R'),
               ('Student talk %', 26, 'R'), ('Particip./student-h', 32, 'R'), ('Distract./student-h', 32, 'R')], team_rows, heat_cols=(3,))
    pdf.h2('Meetings', 'Teacher speaking seconds come from the instructor device microphone; the room column is the average number of '
           'people the classroom camera detected.')
    pdf.table([('Date', 28, 'L'), ('Class', 40, 'L'), ('Meeting', 56, 'L'), ('Attended', 18, 'R'), ('Attentive %', 20, 'R'),
               ('Teacher %', 18, 'R'), ('Student %', 18, 'R'), ('Teacher s', 18, 'R'), ('Particip./h', 20, 'R'), ('Room people', 20, 'R')],
              meeting_rows, heat_cols=(4,))
    recs = db.query("""SELECT r.*, t.name AS team_name FROM recordings r JOIN teams t ON t.team_id = r.team_id
                       WHERE t.owner_id = %s AND DATE(r.started_at) BETWEEN %s AND %s ORDER BY r.started_at""", (instructor_id, d_from, d_to))
    pdf.h2(f'Recording history ({len(recs)})')
    pdf.table([('Started', 32, 'L'), ('Class', 44, 'L'), ('Title', 70, 'L'), ('Duration', 20, 'R'), ('Size MB', 18, 'R'), ('Status', 24, 'L'),
               ('Shared', 16, 'L')],
              [[r['started_at'].strftime('%Y-%m-%d %H:%M'), r['team_name'][:28], r['title'][:44],
                f"{r['duration_seconds'] // 60}:{r['duration_seconds'] % 60:02d}", round(r['size_bytes'] / 1048576, 1), r['status'],
                'yes' if r['shared_with_team'] else 'no'] for r in recs])
    return _out(pdf, 'teacher_pdf', f'teacher-{instructor_id}', instructor_id)
