"""
Report generation (report §6.1.5 / class diagram Report): attendance CSV,
engagement CSV (Pandas) and a one-page-per-section PDF summary (fpdf2).
Files are written under reports/ and each export is recorded in the reports table.
"""
import json
from datetime import datetime
from pathlib import Path

import pandas as pd
from flask import current_app
from fpdf import FPDF

from . import db

STATUS_LABEL = {'present': 'Present', 'distracted': 'Distracted', 'sleeping': 'Sleeping', 'absent': 'Absent'}


def session_data(session_id):
    attendance = db.query("""
        SELECT a.student_id, st.roll_no, u.name, a.approved_off_seconds, a.unavailable_seconds, a.disconnected_seconds,
               -- a student who never joined gets a row when the class ends (joined = left = end time): show no times for it
               CASE WHEN a.present_seconds = 0 AND a.left_at = a.joined_at THEN NULL ELSE a.joined_at END AS joined_at,
               CASE WHEN a.present_seconds = 0 AND a.left_at = a.joined_at THEN NULL ELSE a.left_at END AS left_at,
               a.present_seconds, a.attendance_percentage, a.status, a.face_verified,
               (SELECT ROUND(AVG(er.attention_score), 1) FROM engagement_records er WHERE er.session_id = a.session_id AND er.student_id = a.student_id) AS attention,
               (SELECT COUNT(*) FROM engagement_records er WHERE er.session_id = a.session_id AND er.student_id = a.student_id AND er.status = 'distracted') AS distracted_windows,
               (SELECT COUNT(*) FROM engagement_records er WHERE er.session_id = a.session_id AND er.student_id = a.student_id AND er.status = 'sleeping') AS sleeping_windows,
               (SELECT COUNT(*) FROM alerts al WHERE al.session_id = a.session_id AND al.student_id = a.student_id) AS alerts
          FROM attendance a JOIN students st ON st.student_id = a.student_id JOIN users u ON u.user_id = a.student_id
         WHERE a.session_id = %s ORDER BY st.roll_no""", (session_id,))
    alerts = db.query("""SELECT al.created_at, al.type, al.severity, al.message, al.acknowledged, st.roll_no, u.name
                           FROM alerts al JOIN students st ON st.student_id = al.student_id JOIN users u ON u.user_id = al.student_id
                          WHERE al.session_id = %s ORDER BY al.created_at""", (session_id,))
    states = db.one("""SELECT COUNT(*) AS windows, SUM(status='present') AS present, SUM(status='distracted') AS distracted,
                              SUM(status='sleeping') AS sleeping, SUM(status='absent') AS absent, ROUND(AVG(attention_score), 1) AS attention
                         FROM engagement_records WHERE session_id = %s""", (session_id,))
    timeline = db.query("""SELECT DATE_FORMAT(`timestamp`, '%%H:%%i') AS minute, ROUND(AVG(attention_score), 1) AS attention,
                                  SUM(status='present') AS present, SUM(status='distracted') AS distracted,
                                  SUM(status='sleeping') AS sleeping, SUM(status='absent') AS absent
                             FROM engagement_records WHERE session_id = %s
                            GROUP BY DATE_FORMAT(`timestamp`, '%%H:%%i') ORDER BY minute""", (session_id,))
    counts = {k: sum(1 for a in attendance if a['status'] == k) for k in ('present', 'partial', 'absent')}
    # camera time (approved off / unavailable / disconnected): stored at the end of the class; while live, from the history
    from . import camera, services
    total = services.session_seconds(session_id) or 0
    live = camera.durations(session_id)
    for a in attendance:
        d = live.get(a['student_id'])
        if d and not (a['approved_off_seconds'] or a['unavailable_seconds'] or a['disconnected_seconds']):
            a['approved_off_seconds'], a['unavailable_seconds'], a['disconnected_seconds'] = d['approvedOff'], d['unavailable'], d['disconnected']
        parts = [int(a['present_seconds'] or 0), int(a['approved_off_seconds'] or 0), int(a['unavailable_seconds'] or 0),
                 int(a['disconnected_seconds'] or 0)]
        scale = max(total, sum(parts), 1)
        a['bar'] = [round(100.0 * x / scale, 2) for x in parts]
    return {'attendance': attendance, 'alerts': alerts, 'states': states, 'timeline': timeline, 'counts': counts,
            'total_seconds': total, 'camera_history': camera.history(session_id)}


def _meta(session_id):
    return db.one("""SELECT s.*, t.name AS subject, t.code AS room_id, u.name AS instructor_name, i.department
                       FROM sessions s JOIN teams t ON t.team_id = s.team_id
                       JOIN users u ON u.user_id = t.owner_id JOIN instructors i ON i.instructor_id = t.owner_id
                      WHERE s.session_id = %s""", (session_id,))


def _path(session_id, suffix):
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    return Path(current_app.config['REPORTS_DIR']) / f'session-{session_id}-{suffix}-{stamp}'


def _record(instructor_id, session_id, kind, path):
    db.execute('INSERT INTO reports (instructor_id, session_id, type, file_path) VALUES (%s,%s,%s,%s)',
               (instructor_id, session_id, kind, str(path.name)))
    db.log('report', f'{kind} generated', user_id=instructor_id, session_id=session_id)


def attendance_csv(session_id, instructor_id):
    rows = session_data(session_id)['attendance']
    df = pd.DataFrame([{
        'Roll No': r['roll_no'], 'Name': r['name'], 'Status': r['status'].capitalize(),
        'Attendance %': float(r['attendance_percentage']), 'Present (s)': r['present_seconds'],
        'Average attention %': float(r['attention']) if r['attention'] is not None else None,
        'Distracted windows': r['distracted_windows'], 'Sleeping windows': r['sleeping_windows'], 'Alerts': r['alerts'],
        'Face verified': 'Yes' if r['face_verified'] else 'No',
        'Camera off approved (s)': r['approved_off_seconds'], 'Camera unavailable (s)': r['unavailable_seconds'],
        'Disconnected (s)': r['disconnected_seconds'],
        'Joined': r['joined_at'], 'Left': r['left_at'],
    } for r in rows], columns=['Roll No', 'Name', 'Status', 'Attendance %', 'Present (s)', 'Average attention %',
                               'Distracted windows', 'Sleeping windows', 'Alerts', 'Face verified',
                               'Camera off approved (s)', 'Camera unavailable (s)', 'Disconnected (s)', 'Joined', 'Left'])
    path = _path(session_id, 'attendance').with_suffix('.csv')
    df.to_csv(path, index=False, encoding='utf-8-sig')       # BOM so Excel opens it correctly
    _record(instructor_id, session_id, 'attendance_csv', path)
    return path


def engagement_csv(session_id, instructor_id):
    rows = db.query("""SELECT er.`timestamp`, st.roll_no, u.name, er.status, er.attention_score, er.eye_aspect_ratio,
                              er.mouth_aspect_ratio, er.head_yaw, er.head_pitch, er.gaze_offset, er.posture_score, er.faces_count,
                              er.identity_similarity, er.identity_confidence, er.detected_objects
                         FROM engagement_records er JOIN students st ON st.student_id = er.student_id
                         JOIN users u ON u.user_id = er.student_id
                        WHERE er.session_id = %s ORDER BY er.record_id""", (session_id,))
    df = pd.DataFrame([{
        'Timestamp': r['timestamp'], 'Roll No': r['roll_no'], 'Name': r['name'], 'Status': STATUS_LABEL[r['status']],
        'Attention %': float(r['attention_score']),
        'EAR': float(r['eye_aspect_ratio']) if r['eye_aspect_ratio'] is not None else None,
        'MAR': float(r['mouth_aspect_ratio']) if r['mouth_aspect_ratio'] is not None else None,
        'Yaw': float(r['head_yaw']) if r['head_yaw'] is not None else None,
        'Pitch': float(r['head_pitch']) if r['head_pitch'] is not None else None,
        'Gaze': float(r['gaze_offset']) if r['gaze_offset'] is not None else None,
        'Drift %': float(r['posture_score']) if r['posture_score'] is not None else None,
        'Faces': r['faces_count'],
        'Face similarity (SFace)': float(r['identity_similarity']) if r['identity_similarity'] is not None else None,
        'LBPH distance': float(r['identity_confidence']) if r['identity_confidence'] is not None else None,
        'Objects': ', '.join(o['name'] for o in json.loads(r['detected_objects'])) if r['detected_objects'] else '',
    } for r in rows], columns=['Timestamp', 'Roll No', 'Name', 'Status', 'Attention %', 'EAR', 'MAR', 'Yaw', 'Pitch',
                               'Gaze', 'Drift %', 'Faces', 'Face similarity (SFace)', 'LBPH distance', 'Objects'])
    path = _path(session_id, 'engagement').with_suffix('.csv')
    df.to_csv(path, index=False, encoding='utf-8-sig')
    _record(instructor_id, session_id, 'engagement_csv', path)
    return path


def _latin(text):
    """Core PDF fonts are Latin-1 only; replace anything else so names never crash the export."""
    return (str(text if text is not None else '').replace('–', '-').replace('—', '-')
            .replace('“', '"').replace('”', '"').replace('‘', "'").replace('’', "'").replace('…', '...').encode('latin-1', 'replace').decode('latin-1'))


class _PDF(FPDF):
    def header(self):
        self.set_fill_color(15, 44, 89)
        self.rect(0, 0, self.w, 16, 'F')
        self.set_xy(10, 4)
        self.set_text_color(255, 255, 255)
        self.set_font('Helvetica', 'B', 13)
        self.cell(0, 8, 'EDUWatch - Meeting Report', new_x='LMARGIN', new_y='NEXT')
        self.set_text_color(20, 20, 20)
        self.ln(6)

    def footer(self):
        self.set_y(-12)
        self.set_font('Helvetica', '', 8)
        self.set_text_color(110, 110, 110)
        self.cell(0, 6, f'Generated {datetime.now():%Y-%m-%d %H:%M} | Page {self.page_no()}/{{nb}}', align='C')


def session_pdf(session_id, instructor_id):
    meta = _meta(session_id)
    data = session_data(session_id)
    pdf = _PDF(orientation='P', unit='mm', format='A4')
    pdf.alias_nb_pages()
    pdf.set_auto_page_break(True, 15)
    pdf.add_page()

    pdf.set_font('Helvetica', 'B', 15)
    pdf.cell(0, 8, _latin(meta['title']), new_x='LMARGIN', new_y='NEXT')
    pdf.set_font('Helvetica', '', 10)
    end = meta['end_time'] or datetime.now()
    meta['start_time'] = meta['start_time'] or end
    minutes = max(1, int((end - meta['start_time']).total_seconds() // 60))
    for label, value in (('Subject', meta['subject']), ('Room ID', meta['room_id']),
                         ('Instructor', f"{meta['instructor_name']}" + (f" ({meta['department']})" if meta['department'] else '')),
                         ('Time', f"{meta['start_time']:%Y-%m-%d %H:%M} to {end:%H:%M} ({minutes} min)"),
                         ('Status', meta['status'].capitalize())):
        pdf.set_font('Helvetica', 'B', 10)
        pdf.cell(28, 6, label)
        pdf.set_font('Helvetica', '', 10)
        pdf.cell(0, 6, _latin(value), new_x='LMARGIN', new_y='NEXT')
    pdf.ln(3)

    # Summary cards
    st = data['states'] or {}
    windows = int(st.get('windows') or 0)
    pct = lambda k: f"{(int(st.get(k) or 0) * 100 / windows):.0f}%" if windows else '-'  # noqa: E731
    cards = [('Students', len(data['attendance'])), ('Present', data['counts']['present']),
             ('Partial', data['counts']['partial']), ('Absent', data['counts']['absent']),
             ('Avg attention', f"{st.get('attention') or 0}%"), ('Alerts', len(data['alerts']))]
    w = (pdf.w - 20) / len(cards)
    y = pdf.get_y()
    for i, (label, value) in enumerate(cards):
        x = 10 + i * w
        pdf.set_fill_color(240, 244, 250)
        pdf.rect(x + 1, y, w - 2, 16, 'F')
        pdf.set_xy(x + 1, y + 2)
        pdf.set_font('Helvetica', 'B', 13)
        pdf.cell(w - 2, 6, _latin(value), align='C')
        pdf.set_xy(x + 1, y + 9)
        pdf.set_font('Helvetica', '', 8)
        pdf.cell(w - 2, 5, label, align='C')
    pdf.set_xy(10, y + 20)
    pdf.set_font('Helvetica', '', 9)
    pdf.cell(0, 5, f"Time in each state (all analysis windows): present {pct('present')}, distracted {pct('distracted')}, "
                   f"sleeping {pct('sleeping')}, absent {pct('absent')}.", new_x='LMARGIN', new_y='NEXT')
    pdf.ln(3)

    # Attendance table
    pdf.set_font('Helvetica', 'B', 12)
    pdf.cell(0, 7, 'Attendance', new_x='LMARGIN', new_y='NEXT')
    cols = [('Roll No', 22), ('Name', 38), ('Status', 17), ('Attend.', 15), ('Attention', 17), ('Cam off*', 15), ('No cam', 14),
            ('Distr.', 12), ('Sleep', 12), ('Alerts', 12), ('Face', 11)]

    def _ms(x):
        x = int(x or 0)
        return f"{x // 60}:{x % 60:02d}" if x else '-'
    _table_head(pdf, cols)
    pdf.set_font('Helvetica', '', 8.5)
    for i, r in enumerate(data['attendance']):
        fill = i % 2 == 1
        pdf.set_fill_color(247, 249, 252)
        vals = [r['roll_no'], r['name'][:34], r['status'].capitalize(), f"{float(r['attendance_percentage']):.0f}%",
                f"{float(r['attention']):.0f}%" if r['attention'] is not None else '-',
                _ms(r['approved_off_seconds']), _ms((r['unavailable_seconds'] or 0) + (r['disconnected_seconds'] or 0)), r['distracted_windows'],
                r['sleeping_windows'], r['alerts'], 'Yes' if r['face_verified'] else 'No']
        for (_, cw), v in zip(cols, vals):
            pdf.cell(cw, 6, _latin(v), border=0, fill=fill)
        pdf.ln(6)
    if not data['attendance']:
        pdf.cell(0, 6, 'No students in this classroom.', new_x='LMARGIN', new_y='NEXT')
    pdf.set_font('Helvetica', 'I', 7.5)
    pdf.cell(0, 5, _latin('* Cam off = camera off with the teacher\'s approval; No cam = camera unavailable or disconnected (min:s). '
                          'Neither counts as verified presence.'), new_x='LMARGIN', new_y='NEXT')
    pdf.ln(4)

    # Attention timeline (per minute)
    if data['timeline']:
        pdf.set_font('Helvetica', 'B', 12)
        pdf.cell(0, 7, 'Class attention per minute', new_x='LMARGIN', new_y='NEXT')
        top = pdf.get_y() + 2
        chart_h, chart_w = 38, pdf.w - 30
        pdf.set_draw_color(200, 205, 215)
        pdf.line(20, top + chart_h, 20 + chart_w, top + chart_h)
        pdf.set_font('Helvetica', '', 7)
        for v in (0, 50, 100):
            yy = top + chart_h - chart_h * v / 100
            pdf.text(12, yy + 1, f'{v}%')
            pdf.line(20, yy, 20 + chart_w, yy)
        n = len(data['timeline'])
        bw = chart_w / n
        pdf.set_fill_color(29, 95, 191)
        for i, t in enumerate(data['timeline']):
            h = chart_h * float(t['attention'] or 0) / 100
            pdf.rect(20 + i * bw + bw * 0.15, top + chart_h - h, bw * 0.7, h, 'F')
            if n <= 20 or i % max(1, n // 12) == 0:
                pdf.text(20 + i * bw + bw * 0.1, top + chart_h + 4, t['minute'])
        pdf.set_y(top + chart_h + 8)

    # Alerts
    pdf.set_font('Helvetica', 'B', 12)
    pdf.cell(0, 7, f"Alerts ({len(data['alerts'])})", new_x='LMARGIN', new_y='NEXT')
    acols = [('Time', 18), ('Roll No', 26), ('Type', 30), ('Severity', 18), ('Message', 98)]
    _table_head(pdf, acols)
    pdf.set_font('Helvetica', '', 8.5)
    for a in data['alerts'][:300]:
        vals = [f"{a['created_at']:%H:%M:%S}", a['roll_no'], a['type'].replace('_', ' '), a['severity'], a['message'][:70]]
        for (_, cw), v in zip(acols, vals):
            pdf.cell(cw, 6, _latin(v))
        pdf.ln(6)
    if not data['alerts']:
        pdf.cell(0, 6, 'No alerts were raised in this session.', new_x='LMARGIN', new_y='NEXT')

    path = _path(session_id, 'report').with_suffix('.pdf')
    pdf.output(str(path))
    _record(instructor_id, session_id, 'session_pdf', path)
    return path


def _table_head(pdf, cols):
    pdf.set_font('Helvetica', 'B', 8.5)
    pdf.set_fill_color(15, 44, 89)
    pdf.set_text_color(255, 255, 255)
    for name, cw in cols:
        pdf.cell(cw, 6.5, name, fill=True)
    pdf.ln(6.5)
    pdf.set_text_color(20, 20, 20)

