"""Offline regression tests for the new session homework/payment rules.

These extract only pure functions from app.py so they can run even when Flask
is not installed in the code-preparation environment.
"""
import ast
import json
import math
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'app.py').read_text(encoding='utf-8')
TREE = ast.parse(SOURCE)


def load_function(name, namespace):
    node = next(n for n in TREE.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name)
    module = ast.Module(body=[node], type_ignores=[])
    exec(compile(module, str(ROOT / 'app.py'), 'exec'), namespace)
    return namespace[name]


class Cursor:
    def __init__(self, row=None): self.row = row
    def fetchone(self): return self.row


class FakeDB:
    def __init__(self, session_row, lesson_row=None):
        self.session_row = session_row
        self.lesson_row = lesson_row or {'objectives': 'Objectifs pédagogiques définis', 'content': 'x' * 150}
    def execute(self, sql, params=()):
        normalized = ' '.join(sql.lower().split())
        if normalized.startswith('select * from tutor_sessions'):
            return Cursor(self.session_row)
        if normalized.startswith('select objectives,content from tutor_session_lessons'):
            return Cursor(self.lesson_row)
        if 'tutor_session_assessment_items' in normalized:
            return Cursor(None)
        raise AssertionError(f'Requête inattendue pendant ce test : {sql}')


class SessionDeliveryPaymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parser_ns = {}
        load_function('parse_assessment_questions', cls.parser_ns)
        cls.parser = staticmethod(cls.parser_ns['parse_assessment_questions'])

    def test_structured_assessment_formats_and_legacy_short_answer(self):
        questions = self.parser(
            'QCM | Quelle lettre suit A dans l’alphabet ? | B;C;D | B | B vient immédiatement après A.\n'
            'GLISSER | Range ces étapes | Lire;Écrire;Relire | Lire;Écrire;Relire | On relit après avoir écrit.\n'
            'COURTE | Donne un exemple de nombre pair | - | 8 | Un nombre pair est divisible par deux.', 3)
        self.assertEqual([q['type'] for q in questions], ['qcm', 'drag_drop', 'short_answer'])
        legacy = self.parser('Explique la photosynthèse | Transformation de lumière en énergie chimique | La plante utilise la lumière.', 1)
        self.assertEqual(legacy[0]['type'], 'short_answer')

    def test_missing_homework_recommends_four_of_ten_when_other_groups_pass(self):
        row = {
            'id': 7, 'tutor_id': 20, 'student_id': 21, 'required_homeworks': 1,
            'required_evaluations': 0, 'checklist_flow': 'modern', 'student_confirm': 1,
            'tutor_confirm': 1, 'escrow_tokens': 10, 'additional_criteria': '',
            'additional_criteria_verified': 0,
        }
        checklist = {
            20: {'session_happened': 1, 'lesson_delivered': 1, 'tutor_presence': 1},
            21: {'session_happened': 1, 'lesson_delivered': 1, 'tutor_presence': 1},
        }
        ns = {
            'math': math, 'json': json,
            'setting_int': lambda key, default=0: default,
            'session_pedagogy_check': lambda c, sid: [],
            '_session_checklist_answers': lambda c, sid: checklist,
            '_homework_tutor_duty_completed': lambda c, sid, slot, minimum: False,
        }
        calc = load_function('calculate_session_settlement_recommendation', ns)
        result = calc(FakeDB(row), 7)
        self.assertEqual(result['percent'], 40)
        self.assertEqual(result['recommended_tokens'], 4)
        self.assertEqual(result['reason'], '1 devoir(s) incomplet(s) sur 1')

    def test_pdf_image_attachment_is_only_enabled_for_homework_routes(self):
        save_start = SOURCE.index("def tutor_session_assessment_save(session_id):")
        submit_start = SOURCE.index("def tutor_session_assessment_submit(session_id,assessment_id):")
        grade_start = SOURCE.index("def tutor_session_homework_grade(session_id,assessment_id):")
        save = SOURCE[save_start:submit_start]
        submit = SOURCE[submit_start:grade_start]
        self.assertIn("if kind=='evaluation' and (has_upload or remove_attachment)", save)
        self.assertIn("if has_upload and assessment['kind']!='homework'", submit)
        self.assertIn("kind not in ('evaluation','homework')", save)

    def test_all_new_session_creation_paths_set_modern_checklists_in_correct_column(self):
        calls = []
        for node in ast.walk(TREE):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute) or node.func.attr != 'execute' or not node.args:
                continue
            first = node.args[0]
            if not isinstance(first, (ast.Constant, ast.JoinedStr)):
                continue
            sql = first.value if isinstance(first, ast.Constant) else ''.join(part.value for part in first.values if isinstance(part, ast.Constant))
            if not isinstance(sql, str) or 'INSERT INTO tutor_sessions(' not in sql:
                continue
            params = node.args[1] if len(node.args) > 1 else None
            if not isinstance(params, ast.Tuple):
                continue
            calls.append((node.lineno, sql, len(params.elts)))
        modern_paths = [item for item in calls if "'modern'" in item[1]]
        self.assertGreaterEqual(len(modern_paths), 3)
        for line, sql, params_count in modern_paths:
            self.assertEqual(sql.count('?'), params_count, f'Placeholders incohérents ligne {line}')
            self.assertIn("'modern',?", sql, f"Le marqueur modern doit précéder created_at, ligne {line}")

    def test_payout_waits_for_owner_and_partial_refund_notifies_both(self):
        start = SOURCE.index("def owner_resolve_tutor_session(session_id):")
        end = SOURCE.index("@app.route('/teacher/courses/", start)
        route = SOURCE[start:end]
        self.assertIn("if decision=='partial_payout':", route)
        self.assertIn("_return_session_amount(c,row,refund_amount", route)
        self.assertIn("create_notification(c,row['tutor_id']", route)
        self.assertIn("create_notification(c,row['student_id']", route)
        self.assertIn("BEGIN IMMEDIATE", route)


if __name__ == '__main__':
    unittest.main()
