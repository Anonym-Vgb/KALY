"""Integration smoke tests. Run: python -m unittest discover -s tests"""
import io, os, re, tempfile, unittest, json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from pathlib import Path
TEMP = tempfile.TemporaryDirectory()
os.environ['VAGABOND_DB'] = str(Path(TEMP.name) / 'test.sqlite3')
os.environ['VAGABOND_SECRET_KEY'] = 'test-only-secret-do-not-use-in-production'
os.environ['VAGABOND_OWNER_REGISTRATION_PIN'] = 'test-owner-registration-key-2026-secure'
os.environ['CAMPUS_DISABLE_CHAT_RETENTION_WORKER'] = '1'
os.environ['CAMPUS_DISABLE_SESSION_LIFECYCLE_WORKER'] = '1'
import app as campus

class CampusSmokeTests(unittest.TestCase):
    def setUp(self):
        campus.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        if Path(campus.DB_PATH).exists(): Path(campus.DB_PATH).unlink()
        campus.init_db()
        self.client = campus.app.test_client()
    def csrf(self, client=None, path='/login'):
        client = client or self.client
        html = client.get(path, follow_redirects=True).get_data(as_text=True)
        match = re.search(r'name="_csrf" value="([^"]+)"', html)
        self.assertIsNotNone(match, f'CSRF token absent from {path}')
        return match.group(1)
    def register(self, username, display, password='motdepasse-solide-123', requested='learner', owner=False, approve_fixture=True):
        token=self.csrf(path='/register')
        data={'_csrf':token,'username':username,'display_name':display,'password':password,'requested_role':requested}
        if owner: data.update({'claim_owner':'1','owner_pin':'test-owner-registration-key-2026-secure'})
        response=self.client.post('/register', data=data, follow_redirects=True)
        if approve_fixture and not owner:
            with campus.app.app_context():
                c=campus.get_db()
                c.execute("UPDATE users SET status='approved',approved_at=? WHERE username=? AND status='pending'",(campus.now(),username))
                c.commit()
        return response

    def _create_pending_token_payment(self, status='awaiting_proof', proof_stored=''):
        with campus.app.app_context():
            c=campus.get_db()
            owner=c.execute("SELECT id FROM users WHERE username='owner_test'").fetchone()
            self.assertIsNotNone(owner)
            cur=c.execute("""INSERT INTO token_payment_requests(user_id,requested_tokens,amount_fcfa,method,status,payment_reference,proof_stored,proof_original,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (owner['id'],10,1000,'guided',status,'','' if not proof_stored else proof_stored,'',campus.now()))
            c.commit()
            return cur.lastrowid, owner['id']

    def test_owner_can_reject_token_payment_without_proof(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        payment_id, owner_id=self._create_pending_token_payment(status='awaiting_proof')
        page=self.client.get('/owner/commerce').get_data(as_text=True)
        self.assertIn('Refuser cette demande',page)
        self.assertIn('Aucune preuve reçue',page)
        token=self.csrf(path='/owner/commerce')
        response=self.client.post(f'/owner/commerce/payments/{payment_id}',data={'_csrf':token,'decision':'reject'},follow_redirects=True)
        self.assertEqual(response.status_code,200)
        with campus.app.app_context():
            c=campus.get_db()
            row=c.execute('SELECT status,review_note,granted_tokens FROM token_payment_requests WHERE id=?',(payment_id,)).fetchone()
            self.assertEqual(row['status'],'rejected')
            self.assertIn('aucun justificatif',row['review_note'].lower())
            self.assertEqual(row['granted_tokens'],0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM token_ledger WHERE reference_type='token_payment' AND reference_id=?",(payment_id,)).fetchone()[0],0)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM notifications WHERE user_id=? AND event_key=?',(owner_id,f'token-payment-result:{payment_id}')).fetchone()[0],1)

    def test_token_payment_without_proof_cannot_be_approved(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        payment_id, owner_id=self._create_pending_token_payment(status='awaiting_proof')
        with campus.app.app_context():
            before=campus.get_db().execute('SELECT token_balance FROM users WHERE id=?',(owner_id,)).fetchone()['token_balance']
        token=self.csrf(path='/owner/commerce')
        response=self.client.post(f'/owner/commerce/payments/{payment_id}',data={'_csrf':token,'decision':'approve','granted_tokens':'10','confirmed_amount_fcfa':'1000','receipt_verified':'1'},follow_redirects=True)
        self.assertIn('Impossible d’approuver cette demande',response.get_data(as_text=True))
        with campus.app.app_context():
            c=campus.get_db()
            row=c.execute('SELECT status,granted_tokens FROM token_payment_requests WHERE id=?',(payment_id,)).fetchone()
            self.assertEqual(row['status'],'awaiting_proof')
            self.assertEqual(row['granted_tokens'],0)
            self.assertEqual(c.execute('SELECT token_balance FROM users WHERE id=?',(owner_id,)).fetchone()['token_balance'],before)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM token_ledger WHERE reference_type='token_payment' AND reference_id=?",(payment_id,)).fetchone()[0],0)

    def test_login_is_rate_limited_after_five_failed_attempts(self):
        token=self.csrf(path='/login')
        for _ in range(5):
            response=self.client.post('/login',data={'_csrf':token,'username':'nonexistent-login-target','password':'incorrect'},follow_redirects=True)
            self.assertEqual(response.status_code,200)
        blocked=self.client.post('/login',data={'_csrf':token,'username':'nonexistent-login-target','password':'incorrect'},follow_redirects=False)
        self.assertEqual(blocked.status_code,429)
        self.assertGreater(int(blocked.headers.get('Retry-After','0')),0)
        with campus.app.app_context():
            rows=campus.get_db().execute('SELECT attempt_key,failed_attempts,blocked_until FROM login_attempt_limits').fetchall()
            self.assertEqual(len(rows),1)
            self.assertEqual(len(rows[0]['attempt_key']),64)
            self.assertGreaterEqual(rows[0]['failed_attempts'],5)
            self.assertTrue(rows[0]['blocked_until'])
            self.assertNotIn('nonexistent-login-target',rows[0]['attempt_key'])

    def test_explicit_owner_claim_and_starter_content(self):
        response=self.register('owner_test','Propriétaire Test',owner=True)
        self.assertEqual(response.status_code,200)
        with campus.app.app_context():
            c=campus.get_db()
            user=c.execute('SELECT role,status FROM users WHERE username=?',('owner_test',)).fetchone()
            self.assertEqual((user['role'],user['status']),('owner','approved'))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM courses WHERE status='published' AND COALESCE(is_hidden,0)=0").fetchone()[0],3)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM lessons WHERE status='published'").fetchone()[0],9)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM questions q JOIN quizzes z ON z.id=q.quiz_id WHERE z.status='published'").fetchone()[0],9)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM subscriptions_future').fetchone()[0],0)
    def test_public_registration_waits_for_owner_approval(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        self.client.post('/logout',data={'_csrf':self.csrf(path='/dashboard')},follow_redirects=True)
        self.register('student_test','Étudiant Test',approve_fixture=False)
        with campus.app.app_context():
            row=campus.get_db().execute('SELECT role,status FROM users WHERE username=?',('student_test',)).fetchone()
            self.assertEqual((row['role'],row['status']),('learner','pending'))
            owner_id=campus.get_db().execute("SELECT id FROM users WHERE role='owner'").fetchone()['id']
            student_id=campus.get_db().execute("SELECT id FROM users WHERE username='student_test'").fetchone()['id']
            self.assertEqual(campus.get_db().execute('SELECT COUNT(*) FROM notifications WHERE user_id=? AND event_key=?',(owner_id,f'registration-pending:{student_id}:owner')).fetchone()[0],1)
    def test_approved_but_not_logged_in_user_cannot_view_courses(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        self.client.post('/logout',data={'_csrf':self.csrf(path='/dashboard')},follow_redirects=True)
        self.register('student_test','Étudiant Test')
        # The fixture approves this test account, but registration never creates a login session.
        self.assertEqual(self.client.get('/courses').status_code,302)

    def test_shared_media_urls_use_session_cookie_without_oversized_tab_query(self):
        with campus.app.test_request_context('/community'):
            preview=campus.shared_media_url(41)
            download=campus.shared_media_url(41, download=True)
            session_preview=campus.tutor_session_media_url(17)
            session_download=campus.tutor_session_media_url(17, download=True)
        self.assertEqual(preview, '/shared-media/41')
        self.assertNotIn('tab_session', preview)
        self.assertEqual(download, '/shared-media/41?download=1')
        self.assertEqual(session_preview, '/tutor-session-media/17')
        self.assertNotIn('tab_session', session_preview)
        self.assertEqual(session_download, '/tutor-session-media/17?download=1')

    def test_safe_redirect_removes_legacy_tab_marker_and_caps_url_length(self):
        with campus.app.test_request_context('/'):
            cleaned=campus.safe_redirect_target('/courses?tab_session=legacy-marker&subject=math')
            oversized=campus.safe_redirect_target('/courses?x=' + ('a' * 2000))
        self.assertEqual(cleaned, '/courses?subject=math')
        self.assertEqual(oversized, '/dashboard')

    def test_community_media_can_be_previewed_and_downloaded_by_owner(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        token=self.csrf(path='/community')
        fake_mp4=b'\x00\x00\x00\x18ftypisomfake-test-media'
        response=self.client.post('/community/send', data={
            '_csrf':token, 'message':'Vidéo de test',
            'attachment':(io.BytesIO(fake_mp4),'campus-test.mp4')
        }, content_type='multipart/form-data', follow_redirects=True)
        self.assertEqual(response.status_code,200)
        with campus.app.app_context():
            row=campus.get_db().execute("SELECT id,stored_name FROM shared_media_assets WHERE original_name='campus-test.mp4' ORDER BY id DESC LIMIT 1").fetchone()
            self.assertIsNotNone(row)
            asset_id=row['id']
            stored_path=campus.UPLOADS/row['stored_name']
        try:
            inline=self.client.get(f'/shared-media/{asset_id}')
            self.assertEqual(inline.status_code,200)
            self.assertIn('video/mp4',inline.headers.get('Content-Type',''))
            self.assertTrue(inline.headers.get('Content-Disposition','').lower().startswith('inline'))
            download=self.client.get(f'/shared-media/{asset_id}?download=1')
            self.assertEqual(download.status_code,200)
            self.assertTrue(download.headers.get('Content-Disposition','').lower().startswith('attachment'))
            review=self.client.get('/owner/media-review')
            review_html=review.get_data(as_text=True)
            self.assertIn('playsinline',review_html)
            self.assertIn('Télécharger l’original',review_html)
            self.assertIn('Ouvrir le média',review_html)
        finally:
            stored_path.unlink(missing_ok=True)

    def test_registration_never_auto_assigns_owner(self):
        response=self.register('first_student','Premier étudiant',approve_fixture=False)
        self.assertEqual(response.status_code,200)
        with campus.app.app_context():
            row=campus.get_db().execute('SELECT role,status FROM users WHERE username=?',('first_student',)).fetchone()
            self.assertEqual((row['role'],row['status']),('learner','pending'))
            self.assertEqual(campus.get_db().execute("SELECT COUNT(*) FROM users WHERE role='owner'").fetchone()[0],0)
        html=self.client.get('/register').get_data(as_text=True)
        self.assertIn('Créer le compte propriétaire du campus',html)

    def test_owner_option_disappears_after_owner_claim(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        self.client.post('/logout',data={'_csrf':self.csrf(path='/dashboard')},follow_redirects=True)
        html=self.client.get('/register').get_data(as_text=True)
        self.assertNotIn('Créer le compte propriétaire du campus',html)


    def test_identifier_only_status_lookup_does_not_authenticate_account(self):
        self.register('tracking_student','Suivi Étudiant',approve_fixture=False)
        token=self.csrf(path='/suivi-inscription')
        wrong=self.client.post('/suivi-inscription',data={'_csrf':token,'username':'tracking_student','password':'mot-de-passe-incorrect'},follow_redirects=True)
        self.assertNotIn('En attente</strong>',wrong.get_data(as_text=True))
        response=self.client.post('/suivi-inscription',data={'_csrf':token,'username':'tracking_student','password':'motdepasse-solide-123'},follow_redirects=True)
        self.assertEqual(response.status_code,200)
        self.assertIn('En attente',response.get_data(as_text=True))
        with self.client.session_transaction() as sess:
            self.assertNotIn('user_id',sess)
        self.assertEqual(self.client.get('/courses').status_code,302)

    def test_owner_option_is_visible_even_when_render_pin_needs_configuration(self):
        with patch.object(campus, 'OWNER_REGISTRATION_PIN', ''):
            html=self.client.get('/register').get_data(as_text=True)
            self.assertIn('Créer le compte propriétaire du campus',html)
            self.assertNotIn('VAGABOND_OWNER_REGISTRATION_PIN',html)
            token=self.csrf(path='/register')
            response=self.client.post('/register',data={'_csrf':token,'username':'owner_unconfigured','display_name':'Propriétaire','password':'motdepasse-solide-123','requested_role':'learner','claim_owner':'1','owner_pin':'anything'},follow_redirects=True)
            self.assertIn('création du propriétaire est temporairement indisponible',response.get_data(as_text=True).lower())
            with campus.app.app_context():
                self.assertEqual(campus.get_db().execute("SELECT COUNT(*) FROM users WHERE role='owner'").fetchone()[0],0)


    def test_owner_pin_requested_value_is_accepted(self):
        with patch.object(campus, 'OWNER_REGISTRATION_PIN', '2030405060'):
            token=self.csrf(path='/register')
            response=self.client.post('/register',data={'_csrf':token,'username':'owner_pin_test','display_name':'Propriétaire PIN','password':'motdepasse-solide-123','requested_role':'learner','claim_owner':'1','owner_pin':'2030405060'},follow_redirects=True)
            self.assertEqual(response.status_code,200)
            with campus.app.app_context():
                row=campus.get_db().execute("SELECT role,status FROM users WHERE username='owner_pin_test'").fetchone()
                self.assertEqual((row['role'],row['status']),('owner','approved'))

    def test_public_registration_rejects_administrator_role(self):
        token=self.csrf(path='/register')
        response=self.client.post('/register',data={'_csrf':token,'username':'public_admin','display_name':'Compte non autorisé','password':'motdepasse-solide-123','requested_role':'admin'},follow_redirects=True)
        self.assertIn('uniquement les demandes',response.get_data(as_text=True))
        with campus.app.app_context():
            self.assertIsNone(campus.get_db().execute("SELECT id FROM users WHERE username='public_admin'").fetchone())

    def test_owner_authored_community_message_cannot_be_reported(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db()
            cur=c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",('student_reporter','Étudiant',campus.generate_password_hash('motdepasse-solide-123'),'learner','learner','approved',campus.now(),campus.now()))
            owner_id=c.execute("SELECT id FROM users WHERE username='owner_test'").fetchone()['id']
            message_id=c.execute('INSERT INTO community_messages(user_id,message,created_at) VALUES(?,?,?)',(owner_id,'Message du propriétaire',campus.now())).lastrowid
            c.commit()
        second=campus.app.test_client()
        token=self.csrf(client=second,path='/login')
        second.post('/login',data={'_csrf':token,'username':'student_reporter','password':'motdepasse-solide-123'},follow_redirects=True)
        token=self.csrf(client=second,path='/community')
        response=second.post(f'/community/report/{message_id}',data={'_csrf':token,'reason':'Motif test'},follow_redirects=True)
        self.assertIn('signalements contre le compte propriétaire sont désactivés',response.get_data(as_text=True))
        with campus.app.app_context():
            self.assertEqual(campus.get_db().execute("SELECT COUNT(*) FROM moderation_reports WHERE target_type='community_message' AND target_id=?",(message_id,)).fetchone()[0],0)

    def test_judgment_page_is_owner_only(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        self.client.post('/logout',data={'_csrf':self.csrf(path='/dashboard')},follow_redirects=True)
        self.register('student_test','Étudiant Test')
        token=self.csrf(path='/login')
        self.client.post('/login',data={'_csrf':token,'username':'student_test','password':'motdepasse-solide-123'},follow_redirects=True)
        self.assertEqual(self.client.get('/owner/jugement').status_code,403)

    def test_same_account_can_login_on_multiple_devices(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        first_response=self.client.get('/owner/control-center',follow_redirects=False)
        self.assertEqual(first_response.status_code,200)
        with self.client.session_transaction() as sess:
            first_sid=sess['auth_session_id']
        second=campus.app.test_client()
        token=self.csrf(client=second,path='/login')
        response=second.post('/login',data={'_csrf':token,'username':'owner_test','password':'motdepasse-solide-123'},follow_redirects=False)
        self.assertEqual(response.status_code,302)
        with second.session_transaction() as sess:
            second_sid=sess['auth_session_id']
        self.assertNotEqual(first_sid,second_sid)
        self.assertEqual(self.client.get('/owner/control-center').status_code,200)
        self.assertEqual(second.get('/owner/control-center').status_code,200)
        with campus.app.app_context():
            c=campus.get_db()
            self.assertEqual(c.execute('SELECT COUNT(*) FROM auth_sessions').fetchone()[0],2)

    def test_expired_device_session_does_not_disconnect_another_device(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with self.client.session_transaction() as sess:
            old_sid=sess['auth_session_id']
        stale=campus.time.time()-campus.SESSION_TTL_SECONDS-1
        with campus.app.app_context():
            campus.get_db().execute('UPDATE auth_sessions SET last_activity_at=? WHERE session_id=?',(stale,old_sid))
            campus.get_db().commit()
        second=campus.app.test_client()
        token=self.csrf(client=second,path='/login')
        response=second.post('/login',data={'_csrf':token,'username':'owner_test','password':'motdepasse-solide-123'},follow_redirects=False)
        self.assertEqual(response.status_code,302)
        with second.session_transaction() as sess:
            new_sid=sess['auth_session_id']
        self.assertNotEqual(old_sid,new_sid)
        self.assertEqual(self.client.get('/owner/control-center',follow_redirects=False).status_code,302)
        self.assertEqual(second.get('/owner/control-center').status_code,200)
        with campus.app.app_context():
            row=campus.get_db().execute('SELECT session_id FROM auth_sessions WHERE user_id=(SELECT id FROM users WHERE username=?)',('owner_test',)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row['session_id'],new_sid)

    def test_session_expires_after_thirty_days_without_activity(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        stale=campus.time.time()-campus.SESSION_TTL_SECONDS-1
        with self.client.session_transaction() as sess:
            sess['auth_last_activity_at']=stale
        with campus.app.app_context():
            campus.get_db().execute('UPDATE auth_sessions SET last_activity_at=?',(stale,))
            campus.get_db().commit()
        response=self.client.get('/owner/control-center',follow_redirects=False)
        self.assertEqual(response.status_code,302)
        self.assertIn('/login',response.headers.get('Location',''))
        self.assertIn('30 jours d’inactivité',self.client.get('/login',follow_redirects=True).get_data(as_text=True))
        with campus.app.app_context():
            self.assertEqual(campus.get_db().execute('SELECT COUNT(*) FROM auth_sessions').fetchone()[0],0)

    def test_duplicate_identifier_requests_a_new_identifier_not_login(self):
        self.register('unique_student','Étudiant Un')
        response=self.register('unique_student','Étudiant Deux')
        content=response.get_data(as_text=True)
        self.assertIn('cet identifiant est déjà utilisé',content)
        self.assertIn('Choisis un autre identifiant',content)
        self.assertNotIn('Connecte-toi avec cet identifiant',content)
        with campus.app.app_context():
            self.assertEqual(campus.get_db().execute("SELECT COUNT(*) FROM users WHERE username='unique_student'").fetchone()[0],1)

    def test_different_identifier_can_register_on_same_device(self):
        self.register('student_one','Étudiant Un')
        self.register('student_two','Étudiant Deux')
        with campus.app.app_context():
            self.assertEqual(campus.get_db().execute("SELECT COUNT(*) FROM users WHERE username IN ('student_one','student_two')").fetchone()[0],2)

    def test_teacher_can_request_tokens_and_owner_decides_grant(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db(); c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",('teacher_test','Enseignant Test',campus.generate_password_hash('motdepasse-solide-123'),'teacher','teacher','approved',campus.now(),campus.now())); c.commit()
        self.client.post('/logout',data={'_csrf':self.csrf(path='/dashboard')},follow_redirects=True)
        self.client.post('/login',data={'_csrf':self.csrf(path='/login'),'username':'teacher_test','password':'motdepasse-solide-123'},follow_redirects=True)
        token=self.csrf(path='/teacher/token-requests')
        response=self.client.post('/teacher/token-requests',data={'_csrf':token,'requested_amount':'50','reason':'Préparer plusieurs cours de mathématiques.'},follow_redirects=True)
        self.assertEqual(response.status_code,200)
        with campus.app.app_context():
            row=campus.get_db().execute("SELECT id,status FROM token_requests WHERE requester_id=(SELECT id FROM users WHERE username='teacher_test')").fetchone()
            self.assertEqual(row['status'],'pending')

    def test_csrf_is_required(self):
        response=self.client.post('/login',data={'username':'nobody','password':'wrong'})
        self.assertEqual(response.status_code,400)

    def test_role_aware_guide_is_reopenable_and_can_be_completed(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        response=self.client.get('/admin')
        html=response.get_data(as_text=True)
        self.assertIn('GUIDE DU PROPRIÉTAIRE',html)
        self.assertIn('onboarding-backdrop',html)
        guide=self.client.get('/guide')
        self.assertEqual(guide.status_code,200)
        self.assertIn('Pilote ton campus',guide.get_data(as_text=True))
        token=self.csrf(path='/admin')
        completed=self.client.post('/onboarding/complete',data={'_csrf':token},follow_redirects=True)
        self.assertEqual(completed.status_code,200)
        with campus.app.app_context():
            row=campus.get_db().execute("SELECT onboarding_completed_at FROM users WHERE username='owner_test'").fetchone()
            self.assertTrue(row['onboarding_completed_at'])
        self.assertNotIn('onboarding-backdrop',self.client.get('/admin').get_data(as_text=True))

    def test_service_worker_is_served_from_root_scope(self):
        response=self.client.get('/sw.js')
        self.assertEqual(response.status_code,200)
        self.assertIn('self.addEventListener',response.get_data(as_text=True))
        self.assertEqual(response.headers.get('Service-Worker-Allowed'),'/')

    def test_service_worker_does_not_redirect_authenticated_tab_to_login(self):
        self.register('sw_owner_test','Propriétaire SW',owner=True)
        # Simulate production: a registered service worker request does not include
        # the per-tab marker, even when the same browser has an authenticated cookie.
        original_testing=campus.app.testing
        campus.app.testing=False
        try:
            response=self.client.get('/sw.js', follow_redirects=False)
            self.assertEqual(response.status_code,200)
            self.assertNotIn('Location',response.headers)
            self.assertEqual(response.headers.get('Service-Worker-Allowed'),'/')
            self.assertIn('self.addEventListener',response.get_data(as_text=True))
        finally:
            campus.app.testing=original_testing

    def test_push_subscription_can_be_saved_and_removed(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        token=self.csrf(path='/admin')
        subscription={'endpoint':'https://fcm.googleapis.com/subscription/abc','keys':{'p256dh':'test-public-key','auth':'test-auth-key'}}
        response=self.client.post('/api/push/subscribe',json={'_csrf':token,'subscription':subscription},headers={'X-CSRFToken':token})
        self.assertEqual(response.status_code,200)
        with campus.app.app_context():
            self.assertEqual(campus.get_db().execute('SELECT COUNT(*) FROM push_subscriptions').fetchone()[0],1)
        response=self.client.post('/api/push/unsubscribe',json={'_csrf':token,'endpoint':subscription['endpoint']},headers={'X-CSRFToken':token})
        self.assertEqual(response.status_code,200)
        with campus.app.app_context():
            self.assertEqual(campus.get_db().execute('SELECT COUNT(*) FROM push_subscriptions').fetchone()[0],0)

    def test_owner_lands_in_operations_console(self):
        response=self.register('owner_test','Propriétaire Test',owner=True)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.request.path,'/owner/control-center')
        html=response.get_data(as_text=True)
        self.assertIn('Centre de commandement',html)
        self.assertIn('RADAR CAMPUS',html)
        self.assertNotIn('Catalogue des cours',html)
        self.assertIn('header-logout-form',html)
        self.assertIn('Déconnexion',html)

    def test_presence_heartbeat_and_admin_monitoring_data(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        token=self.csrf(path='/admin')
        heart=self.client.post('/api/presence/heartbeat',data={'_csrf':token,'current_path':'/community/dm/999?secret=ignored'})
        self.assertEqual(heart.status_code,200)
        self.assertTrue(heart.get_json()['ok'])
        response=self.client.get('/api/admin/monitoring')
        self.assertEqual(response.status_code,200)
        data=response.get_json()
        self.assertEqual(data['stats']['online_users'],1)
        self.assertEqual(data['online_users'][0]['current_area'],'/community/dm')
        self.assertIn('direct_messages_24h',data['stats'])

    def test_monitoring_is_not_public(self):
        self.assertIn(self.client.get('/admin/monitoring').status_code,(302,401,403))
        self.assertIn(self.client.get('/api/admin/monitoring').status_code,(302,401,403))

    def test_inbox_can_search_and_start_a_private_conversation(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db()
            c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",('contact_target','Contact Target',campus.generate_password_hash('motdepasse-solide-123'),'learner','learner','approved',campus.now(),campus.now()))
            c.commit()
        response=self.client.get('/messages?q=Contact')
        self.assertEqual(response.status_code,200)
        html=response.get_data(as_text=True)
        self.assertIn('Contact Target',html)
        self.assertIn('Ouvrir une conversation privée',html)
        with campus.app.app_context():
            target_id=campus.get_db().execute("SELECT id FROM users WHERE username='contact_target'").fetchone()['id']
        chat=self.client.get(f'/community/dm/{target_id}')
        self.assertEqual(chat.status_code,200)
        chat_html=chat.get_data(as_text=True)
        self.assertIn('direct-message-input',chat_html)
        self.assertIn('chat-timeline',chat_html)
        self.assertIn('data-insert-emoji',chat_html)

    def test_general_chat_uses_compact_composer_and_emoji_controls(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        response=self.client.get('/community')
        self.assertEqual(response.status_code,200)
        html=response.get_data(as_text=True)
        self.assertIn('community-message-input',html)
        self.assertIn('chat-timeline',html)
        self.assertIn('data-insert-emoji',html)
        self.assertIn('community-char-count',html)


    def test_wrong_owner_pin_is_rejected_and_key_is_required(self):
        token=self.csrf(path='/register')
        response=self.client.post('/register',data={'_csrf':token,'username':'bad_owner','display_name':'Faux propriétaire','password':'motdepasse-solide-123','requested_role':'learner','claim_owner':'1','owner_pin':'0000'},follow_redirects=True)
        self.assertEqual(response.status_code,200)
        self.assertIn('Clé propriétaire incorrecte',response.get_data(as_text=True))
        with campus.app.app_context():
            self.assertEqual(campus.get_db().execute("SELECT COUNT(*) FROM users WHERE role='owner'").fetchone()[0],0)

    def test_chat_ajax_requires_fresh_csrf_token_and_posts_message(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        token_response=self.client.get('/api/csrf-token',headers={'Accept':'application/json'})
        self.assertEqual(token_response.status_code,200)
        token=token_response.get_json()['token']
        response=self.client.post('/community/send',data={'_csrf':'stale-token','message':'Test AJAX sécurisé'},headers={'X-CSRFToken':token,'X-Requested-With':'XMLHttpRequest','Accept':'application/json'},follow_redirects=False)
        self.assertEqual(response.status_code,201)
        self.assertTrue(response.get_json()['ok'])
        self.assertEqual(response.get_json()['message']['message'],'Test AJAX sécurisé')

    def test_owner_dashboard_exposes_logout_and_all_permission_controls(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        html=self.client.get('/owner/control-center').get_data(as_text=True)
        self.assertIn('header-logout-form',html)
        self.assertIn('Centre de commandement',html)
        self.assertIn('owner-surveillance',html)
        advanced=self.client.get('/owner/advanced-console').get_data(as_text=True)
        self.assertIn('manage_competitions',advanced)
        self.assertIn('manage_assignments',advanced)
        self.assertIn('manage_resources',advanced)

    def test_advanced_lab_pages_render(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        math_page=self.client.get('/lab/mathematics')
        physics_page=self.client.get('/lab/physics')
        python_page=self.client.get('/lab/python')
        self.assertEqual((math_page.status_code,physics_page.status_code,python_page.status_code),(200,200,200))
        self.assertIn('function-chart',math_page.get_data(as_text=True))
        self.assertIn('projectile-chart',physics_page.get_data(as_text=True))
        self.assertIn('python-plot-pane',python_page.get_data(as_text=True))


    def test_direct_chat_ajax_sends_with_refreshed_csrf(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db()
            c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",('direct_target','Destinataire Test',campus.generate_password_hash('motdepasse-solide-123'),'learner','learner','approved',campus.now(),campus.now()))
            c.commit()
            target_id=c.execute("SELECT id FROM users WHERE username='direct_target'").fetchone()['id']
        token=self.client.get('/api/csrf-token').get_json()['token']
        response=self.client.post(f'/community/dm/{target_id}',data={'_csrf':'ancienne-cle','message':'Message privé de test'},headers={'X-CSRFToken':token,'X-Requested-With':'XMLHttpRequest','Accept':'application/json'})
        self.assertEqual(response.status_code,201)
        self.assertEqual(response.get_json()['message']['message'],'Message privé de test')

    def test_admin_permissions_are_owner_configurable(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db()
            c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",('admin_test','Administrateur Test',campus.generate_password_hash('motdepasse-solide-123'),'admin','admin','approved',campus.now(),campus.now()))
            c.commit(); admin_id=c.execute("SELECT id FROM users WHERE username='admin_test'").fetchone()['id']
        other=self.client.application.test_client()
        token=re.search(r'name="_csrf" value="([^"]+)"',other.get('/login').get_data(as_text=True)).group(1)
        other.post('/login',data={'_csrf':token,'username':'admin_test','password':'motdepasse-solide-123'},follow_redirects=True)
        self.assertEqual(other.get('/admin/monitoring').status_code,403)
        owner_token=self.csrf(path='/admin')
        response=self.client.post(f'/owner/admins/{admin_id}/permissions',data={'_csrf':owner_token,'permission_view_monitoring':'on'})
        self.assertEqual(response.status_code,302)
        self.assertEqual(other.get('/admin/monitoring').status_code,200)
        # Saving an explicit profile with monitoring disabled revokes the capability.
        owner_token=self.csrf(path='/admin')
        self.client.post(f'/owner/admins/{admin_id}/permissions',data={'_csrf':owner_token})
        self.assertEqual(other.get('/admin/monitoring').status_code,403)
        # Even a deliberately configured administrator cannot approve a new account.
        with campus.app.app_context():
            c=campus.get_db()
            pending_id=c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at) VALUES(?,?,?,?,?,?,?)",('pending_admission','Demande en attente',campus.generate_password_hash('motdepasse-solide-123'),'learner','learner','pending',campus.now())).lastrowid
            c.commit()
        admin_token=self.csrf(client=other,path='/admin')
        denied=other.post(f'/admin/users/{pending_id}/approve',data={'_csrf':admin_token})
        self.assertEqual(denied.status_code,403)
        owner_token=self.csrf(path='/owner/advanced-console')
        approved=self.client.post(f'/admin/users/{pending_id}/approve',data={'_csrf':owner_token},follow_redirects=True)
        self.assertEqual(approved.status_code,200)
        with campus.app.app_context():
            status=campus.get_db().execute('SELECT status FROM users WHERE id=?',(pending_id,)).fetchone()['status']
            self.assertEqual(status,'approved')

    def test_video_presentation_supports_common_hosts(self):
        self.assertEqual(campus.video_presentation('https://youtu.be/Abc_123')['kind'], 'embed')
        self.assertEqual(campus.video_presentation('https://www.youtube.com/watch?v=Abc_123')['embed_url'], 'https://www.youtube-nocookie.com/embed/Abc_123')
        self.assertEqual(campus.video_presentation('https://vimeo.com/123456')['kind'], 'embed')
        self.assertEqual(campus.video_presentation('https://cdn.example.org/lesson.mp4')['kind'], 'file')
        self.assertEqual(campus.video_presentation('https://example.org/watch?id=123')['kind'], 'link')

    def test_owner_pin_attempts_are_rate_limited(self):
        for index in range(5):
            token=self.csrf(path='/register')
            response=self.client.post('/register',data={'_csrf':token,'username':f'bad_owner_{index}','display_name':'Candidat invalide','password':'motdepasse-solide-123','requested_role':'learner','claim_owner':'1','owner_pin':'9999'},follow_redirects=True)
            self.assertEqual(response.status_code,200)
        token=self.csrf(path='/register')
        blocked=self.client.post('/register',data={'_csrf':token,'username':'bad_owner_6','display_name':'Candidat bloqué','password':'motdepasse-solide-123','requested_role':'learner','claim_owner':'1','owner_pin':'test-owner-registration-key-2026-secure'},follow_redirects=False)
        self.assertEqual(blocked.status_code,429)
        with campus.app.app_context():
            self.assertEqual(campus.get_db().execute("SELECT COUNT(*) FROM users WHERE role='owner'").fetchone()[0],0)

    def test_admin_competition_creation_requires_owner_granted_permission(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db()
            cur=c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",('admin_test','Administrateur Test',campus.generate_password_hash('motdepasse-solide-123'),'admin','admin','approved',campus.now(),campus.now()))
            admin_id=cur.lastrowid; c.commit()
        # Sign out owner and sign in as an admin with only default account-approval permissions.
        token=self.csrf(path='/admin')
        self.client.post('/logout',data={'_csrf':token},follow_redirects=True)
        self.client.post('/login',data={'_csrf':self.csrf(path='/login'),'username':'admin_test','password':'motdepasse-solide-123'},follow_redirects=True)
        token=self.csrf(path='/competitions')
        denied=self.client.post('/competitions',data={'_csrf':token,'title':'Défi test','description':'Description de test suffisamment longue','kind':'solo'},follow_redirects=False)
        self.assertEqual(denied.status_code,403)


    def test_owner_action_queue_prioritizes_pending_approvals_and_refreshes_every_five_seconds(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db()
            c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at) VALUES(?,?,?,?,?,?,?)",('pending_test','Compte en attente',campus.generate_password_hash('motdepasse-solide-123'),'learner','learner','pending',campus.now()))
            c.commit()
        response=self.client.get('/api/admin/action-queue')
        self.assertEqual(response.status_code,200)
        data=response.get_json()
        self.assertEqual(data['refresh_seconds'],5)
        users=next(item for item in data['actions'] if item['key']=='users')
        self.assertEqual(users['count'],1)
        self.assertTrue(users['url'].startswith('/owner/advanced-console#inscriptions'))

    def test_owner_control_center_and_live_feed_are_owner_only_and_privacy_limited(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        landing=self.client.get('/admin',follow_redirects=False)
        self.assertEqual(landing.status_code,302)
        self.assertIn('/owner/control-center',landing.headers.get('Location',''))
        page=self.client.get('/owner/control-center')
        self.assertEqual(page.status_code,200)
        self.assertIn('Centre de commandement',page.get_data(as_text=True))
        feed=self.client.get('/api/owner/live-feed')
        self.assertEqual(feed.status_code,200)
        data=feed.get_json()
        self.assertIn('events',data)
        self.assertIn('privacy_note',data)
        for event in data['events']:
            self.assertNotIn('details',event)
            self.assertNotIn('ip_address',event)
            self.assertNotIn('message_body',event)

    def test_owner_action_queue_includes_pending_course_access_requests(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db()
            student=c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",
                ('access_student','Étudiant test',campus.generate_password_hash('motdepasse-solide-123'),'learner','learner','approved',campus.now(),campus.now())).lastrowid
            c.execute("INSERT INTO course_access_requests(student_id,requested_count,created_at) VALUES(?,?,?)",(student,4,campus.now()))
            c.commit()
        response=self.client.get('/api/admin/action-queue')
        self.assertEqual(response.status_code,200)
        data=response.get_json()
        item=next(item for item in data['actions'] if item['key']=='access_requests')
        self.assertEqual(item['count'],1)
        self.assertIn('#acces-cours',item['url'])
        self.assertIn('access_requests', (Path(campus.BASE)/'templates'/'admin.html').read_text(encoding='utf-8'))


    def test_redirect_does_not_append_tab_markers_to_request_urls(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        response=self.client.get('/dashboard',follow_redirects=False)
        self.assertEqual(response.status_code,302)
        location=response.headers.get('Location','')
        self.assertIn('/admin',location)
        self.assertNotIn('tab_session',location)

    def test_course_access_request_notifies_student_owner_and_monitoring(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db()
            student_id=c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",
                ('bot_student','Étudiant Bot',campus.generate_password_hash('motdepasse-solide-123'),'learner','learner','approved',campus.now(),campus.now())).lastrowid
            c.commit()
        student_client=campus.app.test_client()
        login_csrf=self.csrf(client=student_client,path='/login')
        student_client.post('/login',data={'_csrf':login_csrf,'username':'bot_student','password':'motdepasse-solide-123'},follow_redirects=True)
        form_csrf=self.csrf(client=student_client,path='/course-access')
        response=student_client.post('/course-access',data={'_csrf':form_csrf,'requested_count':'4'},follow_redirects=True)
        self.assertEqual(response.status_code,200)
        with campus.app.app_context():
            c=campus.get_db()
            request_row=c.execute("SELECT id FROM course_access_requests WHERE student_id=? AND status='pending'",(student_id,)).fetchone()
            self.assertIsNotNone(request_row)
            student_notifications=c.execute("SELECT title,body FROM notifications WHERE user_id=? AND event_key=?",(student_id,f'course-access-submitted:{request_row["id"]}')).fetchall()
            owner_id=c.execute("SELECT id FROM users WHERE role='owner'").fetchone()['id']
            owner_notifications=c.execute("SELECT title,body FROM notifications WHERE user_id=? AND event_key=?",(owner_id,f'course-access:{request_row["id"]}')).fetchall()
            self.assertTrue(any('Bot Campus' in r['title'] for r in student_notifications))
            self.assertTrue(any('Bot Campus' in r['title'] for r in owner_notifications))
        monitoring=self.client.get('/api/admin/monitoring')
        self.assertEqual(monitoring.status_code,200)
        self.assertGreaterEqual(monitoring.get_json()['stats']['pending_access_requests'],1)

    def test_general_announcement_broadcasts_a_notification_to_approved_members(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db()
            c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",('reader_test','Lecteur Test',campus.generate_password_hash('motdepasse-solide-123'),'learner','learner','approved',campus.now(),campus.now()))
            c.commit()
        response=self.client.post('/announcements/new',data={'_csrf':self.csrf(path='/announcements'),'title':'Annonce générale test','body':'Message général de test suffisamment détaillé.'},follow_redirects=True)
        self.assertEqual(response.status_code,200)
        self.assertIn('Annonce publiée',response.get_data(as_text=True))
        with campus.app.app_context():
            c=campus.get_db()
            self.assertEqual(c.execute("SELECT COUNT(*) FROM announcements WHERE title='Annonce générale test'").fetchone()[0],1)
            reader=c.execute("SELECT id FROM users WHERE username='reader_test'").fetchone()['id']
            self.assertEqual(c.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND kind='announcement'",(reader,)).fetchone()[0],1)

    def test_news_api_returns_an_editor_feed_payload(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        payload=[{'title':'Actualité de test','link':'https://example.org/news','description':'Exemple','published':'','source':'Test','image':'https://example.org/news.jpg'}]
        with patch.object(campus,'fetch_news_items',return_value=payload):
            response=self.client.get('/api/news')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.get_json()['items'][0]['source'],'Test')
        self.assertEqual(response.get_json()['items'][0]['image'],'https://example.org/news.jpg')

    def test_chemistry_lab_renders_a_disclaimer_and_interactive_calculation(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        response=self.client.get('/labs/chemistry')
        self.assertEqual(response.status_code,200)
        html=response.get_data(as_text=True)
        self.assertIn('Laboratoire de chimie virtuelle',html)
        self.assertIn('chem-dilution-chart',html)
        self.assertIn('Simulation pédagogique uniquement',html)
        self.assertIn('chem-export',html)

    def test_admin_sidebar_hides_features_without_permission(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db()
            c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",('admin_test','Administrateur Test',campus.generate_password_hash('motdepasse-solide-123'),'admin','admin','approved',campus.now(),campus.now()))
            c.commit(); admin_id=c.execute("SELECT id FROM users WHERE username='admin_test'").fetchone()['id']
        other=self.client.application.test_client()
        token=re.search(r'name="_csrf" value="([^"]+)"',other.get('/login').get_data(as_text=True)).group(1)
        other.post('/login',data={'_csrf':token,'username':'admin_test','password':'motdepasse-solide-123'},follow_redirects=True)
        html=other.get('/admin').get_data(as_text=True)
        self.assertNotIn('sidebar-live-dot',html)
        self.assertNotIn('Créer des devoirs',html)
        self.assertNotIn('Ressources et médias',html)
        owner_token=self.csrf(path='/admin')
        self.client.post(f'/owner/admins/{admin_id}/permissions',data={'_csrf':owner_token,'permission_manage_assignments':'on','permission_manage_resources':'on','permission_view_monitoring':'on'})
        html=other.get('/admin').get_data(as_text=True)
        self.assertIn('sidebar-live-dot',html)
        self.assertIn('Créer des devoirs',html)
        self.assertIn('Ressources et médias',html)


    def test_paid_session_photo_is_visible_and_exported_in_journal(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db()
            c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",('session_student','Étudiant Séance',campus.generate_password_hash('motdepasse-solide-123'),'learner','learner','approved',campus.now(),campus.now()))
            c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",('session_tutor','Tuteur Séance',campus.generate_password_hash('motdepasse-solide-123'),'teacher','teacher','approved',campus.now(),campus.now()))
            student_id=c.execute("SELECT id FROM users WHERE username='session_student'").fetchone()['id']
            tutor_id=c.execute("SELECT id FROM users WHERE username='session_tutor'").fetchone()['id']
            started=datetime.now(timezone.utc); started_text=started.isoformat(timespec='seconds'); ended_text=(started+timedelta(hours=3)).isoformat(timespec='seconds'); expiry_text=(started+timedelta(hours=75)).isoformat(timespec='seconds')
            cur=c.execute("INSERT INTO tutor_sessions(student_id,tutor_id,subject,duration_hours,price_tokens,status,escrow_tokens,created_at,accepted_at,lesson_started_at,lesson_ends_at,student_room_expires_at,pedagogical_stage) VALUES(?,?,?,?,?,'in_progress',?,?,?,?,?,?,'live')",(student_id,tutor_id,'Mathématiques',3,10,10,started_text,started_text,started_text,ended_text,expiry_text))
            session_id=cur.lastrowid; c.commit()
        student=campus.app.test_client()
        token=self.csrf(client=student,path='/login')
        student.post('/login',data={'_csrf':token,'username':'session_student','password':'motdepasse-solide-123'},follow_redirects=True)
        token=self.csrf(client=student,path='/tutor-sessions')
        # Small valid-signature PNG fixture; the application checks type/size and serves uploads privately.
        png=bytes.fromhex('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c636000020000050001a5f645400000000049454e44ae426082')
        response=student.post(f'/tutor-sessions/{session_id}/messages',data={'_csrf':token,'message':'Voici la figure de l’exercice.','attachment':(io.BytesIO(png),'figure.png')},content_type='multipart/form-data',follow_redirects=True)
        self.assertEqual(response.status_code,200)
        with campus.app.app_context():
            c=campus.get_db()
            asset=c.execute("SELECT a.* FROM tutor_session_media a JOIN tutor_session_messages m ON m.id=a.message_id WHERE m.session_id=?",(session_id,)).fetchone()
            self.assertIsNotNone(asset)
            self.assertEqual(asset['status'],'pending')
            self.assertTrue((campus.UPLOADS/asset['stored_name']).is_file())
            media_id=asset['id']
        self.assertEqual(student.get(f'/tutor-session-media/{media_id}').status_code,200)
        journal=student.get(f'/tutor-sessions/{session_id}/journal.csv')
        self.assertEqual(journal.status_code,200)
        self.assertIn('Voici la figure de l’exercice.',journal.get_data(as_text=True))

    def test_owner_can_certify_a_session_attachment_with_a_reason(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db()
            c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",('session_student','Étudiant Séance',campus.generate_password_hash('motdepasse-solide-123'),'learner','learner','approved',campus.now(),campus.now()))
            c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",('session_tutor','Tuteur Séance',campus.generate_password_hash('motdepasse-solide-123'),'teacher','teacher','approved',campus.now(),campus.now()))
            student_id=c.execute("SELECT id FROM users WHERE username='session_student'").fetchone()['id']
            tutor_id=c.execute("SELECT id FROM users WHERE username='session_tutor'").fetchone()['id']
            session_id=c.execute("INSERT INTO tutor_sessions(student_id,tutor_id,subject,duration_hours,price_tokens,status,escrow_tokens,created_at,accepted_at) VALUES(?,?,?,?,?,'in_progress',?,?,?)",(student_id,tutor_id,'Physique',2,5,5,campus.now(),campus.now())).lastrowid
            msg_id=c.execute('INSERT INTO tutor_session_messages(session_id,sender_id,message,created_at) VALUES(?,?,?,?)',(session_id,student_id,'Schéma sur les forces',campus.now())).lastrowid
            media_id=c.execute("INSERT INTO tutor_session_media(message_id,uploader_id,original_name,stored_name,mime_type,size_bytes,created_at) VALUES(?,?,?,?,?,?,?)",(msg_id,student_id,'forces.png','test_session_forces.png','image/png',8,campus.now())).lastrowid
            c.commit()
        token=self.csrf(path='/owner/media-review')
        response=self.client.post(f'/owner/tutor-session-media/{media_id}',data={'_csrf':token,'decision':'certify','certification_label':'Schéma lisible et adapté'},follow_redirects=True)
        self.assertEqual(response.status_code,200)
        with campus.app.app_context():
            row=campus.get_db().execute('SELECT status,certification_label,reviewed_by FROM tutor_session_media WHERE id=?',(media_id,)).fetchone()
            self.assertEqual(row['status'],'certified')
            self.assertEqual(row['certification_label'],'Schéma lisible et adapté')
            self.assertIsNotNone(row['reviewed_by'])

    def test_tutor_payout_requires_complete_pedagogical_evidence(self):
        with campus.app.app_context():
            c=campus.get_db()
            password=campus.generate_password_hash('motdepasse-solide-123')
            c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",('pedagogy_student','Élève Pédagogie',password,'learner','learner','approved',campus.now(),campus.now()))
            c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",('pedagogy_tutor','Tuteur Pédagogie',password,'teacher','teacher','approved',campus.now(),campus.now()))
            student_id=c.execute("SELECT id FROM users WHERE username='pedagogy_student'").fetchone()['id']
            tutor_id=c.execute("SELECT id FROM users WHERE username='pedagogy_tutor'").fetchone()['id']
            started=datetime.now(timezone.utc); st=started.isoformat(timespec='seconds'); end=(started+timedelta(hours=1)).isoformat(timespec='seconds'); expiry=(started+timedelta(hours=73)).isoformat(timespec='seconds')
            session_id=c.execute("INSERT INTO tutor_sessions(student_id,tutor_id,subject,duration_hours,price_tokens,status,escrow_tokens,created_at,accepted_at,lesson_started_at,lesson_ends_at,student_room_expires_at,pedagogical_stage) VALUES(?,?,?,?,?,'in_progress',?,?,?,?,?,?,'live')",(student_id,tutor_id,'Mathématiques',1,10,10,st,st,st,end,expiry)).lastrowid
            c.commit()
            self.assertTrue(campus.session_pedagogy_check(c,session_id))
            stamp=campus.now()
            c.execute('INSERT INTO tutor_session_lessons(session_id,author_id,title,objectives,content,examples,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',(session_id,tutor_id,'Équations','Résoudre une équation et vérifier le résultat','Une équation est une égalité qui contient une inconnue. Pour résoudre x + 2 = 5, on soustrait 2 des deux côtés et on vérifie ensuite que la valeur trouvée rend les deux membres égaux.','Exemple corrigé : x = 3, puisque 3 + 2 = 5.',stamp,stamp))
            c.execute('INSERT INTO tutor_session_journal(session_id,author_id,entry_type,topic,activities,created_at) VALUES(?,?,?,?,?,?)',(session_id,tutor_id,'progress','Équations','Nous avons expliqué une méthode de résolution et vérifié les calculs.',stamp))
            c.execute('INSERT INTO tutor_session_messages(session_id,sender_id,message,created_at) VALUES(?,?,?,?)',(session_id,tutor_id,'Explication et assistance apportées pendant la séance.',stamp))
            for kind,count in [('evaluation',5),('homework',10)]:
                questions=[{'prompt':f'Question détaillée numéro {i+1} : explique la méthode.', 'expected_answer':'Réponse attendue expliquée.', 'explanation':'La correction montre les étapes et la vérification.'} for i in range(count)]
                c.execute('INSERT INTO tutor_session_assessments(session_id,kind,title,instructions,questions_json,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)',(session_id,kind,'Évaluation' if kind=='evaluation' else 'Devoir','Réponds à toutes les questions.',json.dumps(questions,ensure_ascii=False),'published',stamp,stamp))
            c.commit()
            self.assertEqual(campus.session_pedagogy_check(c,session_id),[])

    def test_owner_can_reach_bot_settings_and_review_pending_general_chat_media(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db()
            owner=c.execute("SELECT id FROM users WHERE username='owner_test'").fetchone()
            message_id=c.execute(
                "INSERT INTO community_messages(user_id,message,created_at) VALUES(?,?,?)",
                (owner['id'],'Pièce jointe à examiner',campus.now())
            ).lastrowid
            asset_id=c.execute("""INSERT INTO shared_media_assets(
                uploader_id,context_type,context_id,original_name,stored_name,mime_type,size_bytes,created_at
            ) VALUES(?,?,?,?,?,?,?,?)""",(
                owner['id'],'community_message',message_id,'test-pending.png','missing-test-pending.png','image/png',8,campus.now()
            )).lastrowid
            c.execute('UPDATE community_messages SET attachment_asset_id=? WHERE id=?',(asset_id,message_id))
            c.commit()

        community=self.client.get('/community')
        self.assertEqual(community.status_code,200)
        community_html=community.get_data(as_text=True)
        self.assertIn('Certifier les médias',community_html)
        self.assertIn('Examiner / certifier ce média',community_html)
        self.assertIn(f'#media-{asset_id}',community_html)

        review=self.client.get('/owner/media-review')
        self.assertEqual(review.status_code,200)
        self.assertIn('Certifier ce média',review.get_data(as_text=True))

        settings=self.client.get('/owner/bot-settings')
        self.assertEqual(settings.status_code,200)
        settings_html=settings.get_data(as_text=True)
        self.assertIn('Paramètres de Bot Campus',settings_html)
        self.assertIn('Validation technique automatique des médias du chat général',settings_html)
        self.assertIn('ne réalise pas d’analyse visuelle par IA',settings_html)
        self.assertIn('chat_media_retention_minutes',settings_html)
        self.assertIn('chat_message_retention_days',settings_html)
        self.assertIn('Nettoyer maintenant',settings_html)

        queue=self.client.get('/api/admin/action-queue')
        self.assertEqual(queue.status_code,200)
        media_action=next(item for item in queue.get_json()['actions'] if item['key']=='media_review')
        self.assertEqual(media_action['count'],1)
        self.assertEqual(media_action['url'],'/owner/media-review')

    def test_bot_settings_auto_media_certification_is_off_by_default_and_owner_only(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        settings=self.client.get('/owner/bot-settings')
        self.assertEqual(settings.status_code,200)
        html=settings.get_data(as_text=True)
        self.assertIn('name="bot_auto_certify_community_media"',html)
        self.assertNotIn('name="bot_auto_certify_community_media" checked',html)

        with campus.app.app_context():
            c=campus.get_db()
            c.execute("INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at) VALUES(?,?,?,?,?,?,?,?)",(
                'student_settings','Étudiant Paramètres',campus.generate_password_hash('motdepasse-solide-123'),'learner','learner','approved',campus.now(),campus.now()
            ))
            c.commit()
        student_client=campus.app.test_client()
        token=self.csrf(client=student_client,path='/login')
        login=student_client.post('/login',data={'_csrf':token,'username':'student_settings','password':'motdepasse-solide-123'},follow_redirects=False)
        self.assertIn(login.status_code,(302,303))
        forbidden=student_client.get('/owner/bot-settings',follow_redirects=False)
        self.assertEqual(forbidden.status_code,403)

    def test_assessment_parser_rejects_incomplete_questions(self):
        parsed=campus.parse_assessment_questions('Résoudre x + 2 = 5 | x = 3 | Soustraire 2 des deux côtés.',1)
        self.assertEqual(len(parsed),1)
        self.assertEqual(parsed[0]['expected_answer'],'x = 3')
        with self.assertRaises(ValueError):
            campus.parse_assessment_questions('Question trop courte | réponse | explication',1)
        with self.assertRaises(ValueError):
            campus.parse_assessment_questions('Question suffisamment détaillée | | explication',1)



    def test_chat_media_retention_deletes_only_chat_media_and_keeps_course_files(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        old_stamp=(datetime.now(timezone.utc)-timedelta(minutes=20)).isoformat(timespec='seconds')
        chat_filename='test-chat-retention-'+os.urandom(4).hex()+'.png'
        course_filename='test-course-retention-'+os.urandom(4).hex()+'.mp4'
        chat_path=campus.UPLOADS/chat_filename
        course_path=campus.UPLOADS/course_filename
        chat_path.write_bytes(b'chat test')
        course_path.write_bytes(b'course test')
        try:
            with campus.app.app_context():
                c=campus.get_db()
                owner=c.execute("SELECT id FROM users WHERE username='owner_test'").fetchone()
                self.assertIsNotNone(owner)
                message_id=c.execute('INSERT INTO community_messages(user_id,message,created_at) VALUES(?,?,?)',
                                     (owner['id'],'Média partagé',old_stamp)).lastrowid
                chat_asset_id=c.execute('''INSERT INTO shared_media_assets(uploader_id,context_type,context_id,original_name,stored_name,mime_type,size_bytes,status,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?)''',(owner['id'],'community_message',message_id,chat_filename,chat_filename,'image/png',9,'certified',old_stamp)).lastrowid
                course_asset_id=c.execute('''INSERT INTO shared_media_assets(uploader_id,context_type,context_id,original_name,stored_name,mime_type,size_bytes,status,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?)''',(owner['id'],'course_video',999999,course_filename,course_filename,'video/mp4',12,'certified',old_stamp)).lastrowid
                c.execute('UPDATE community_messages SET attachment_asset_id=? WHERE id=?',(chat_asset_id,message_id))
                c.commit()
                result=campus.cleanup_chat_retention(c)
                c.commit()
                campus._unlink_retained_chat_files(result['files_to_remove'], c)
                msg=c.execute('SELECT message,attachment_asset_id FROM community_messages WHERE id=?',(message_id,)).fetchone()
                self.assertIsNotNone(msg)
                self.assertIn('expiré',msg['message'].lower())
                self.assertIsNone(msg['attachment_asset_id'])
                self.assertIsNone(c.execute('SELECT id FROM shared_media_assets WHERE id=?',(chat_asset_id,)).fetchone())
                self.assertIsNotNone(c.execute('SELECT id FROM shared_media_assets WHERE id=?',(course_asset_id,)).fetchone())
                self.assertIsNotNone(c.execute('SELECT id FROM users WHERE id=?',(owner['id'],)).fetchone())
                self.assertEqual(result['media_deleted'],1)
                self.assertFalse(chat_path.exists())
                self.assertTrue(course_path.exists())
        finally:
            chat_path.unlink(missing_ok=True)
            course_path.unlink(missing_ok=True)

    def test_chat_text_retention_deletes_old_chat_messages_but_keeps_course_media(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        old_stamp=(datetime.now(timezone.utc)-timedelta(days=3)).isoformat(timespec='seconds')
        chat_filename='test-old-message-media-'+os.urandom(4).hex()+'.png'
        course_filename='test-retained-course-'+os.urandom(4).hex()+'.mp4'
        chat_path=campus.UPLOADS/chat_filename
        course_path=campus.UPLOADS/course_filename
        chat_path.write_bytes(b'old chat media')
        course_path.write_bytes(b'keep course media')
        try:
            with campus.app.app_context():
                c=campus.get_db()
                owner=c.execute("SELECT id FROM users WHERE username='owner_test'").fetchone()
                campus.set_setting(c,'chat_message_retention_days','1')
                campus.set_setting(c,'chat_text_cleanup_enabled','1')
                campus.set_setting(c,'chat_media_cleanup_enabled','0')
                message_id=c.execute('INSERT INTO community_messages(user_id,message,created_at) VALUES(?,?,?)',
                                     (owner['id'],'Ancien message à nettoyer',old_stamp)).lastrowid
                chat_asset_id=c.execute('''INSERT INTO shared_media_assets(uploader_id,context_type,context_id,original_name,stored_name,mime_type,size_bytes,created_at)
                    VALUES(?,?,?,?,?,?,?,?)''',(owner['id'],'community_message',message_id,chat_filename,chat_filename,'image/png',14,old_stamp)).lastrowid
                course_asset_id=c.execute('''INSERT INTO shared_media_assets(uploader_id,context_type,context_id,original_name,stored_name,mime_type,size_bytes,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?)''',(owner['id'],'course_video',999998,course_filename,course_filename,'video/mp4',15,old_stamp)).lastrowid
                c.execute('UPDATE community_messages SET attachment_asset_id=? WHERE id=?',(chat_asset_id,message_id))
                c.commit()
                result=campus.cleanup_chat_retention(c)
                c.commit()
                campus._unlink_retained_chat_files(result['files_to_remove'], c)
                self.assertIsNone(c.execute('SELECT id FROM community_messages WHERE id=?',(message_id,)).fetchone())
                self.assertIsNone(c.execute('SELECT id FROM shared_media_assets WHERE id=?',(chat_asset_id,)).fetchone())
                self.assertIsNotNone(c.execute('SELECT id FROM shared_media_assets WHERE id=?',(course_asset_id,)).fetchone())
                self.assertIsNotNone(c.execute('SELECT id FROM users WHERE id=?',(owner['id'],)).fetchone())
                self.assertEqual(result['messages_deleted'],1)
                self.assertFalse(chat_path.exists())
                self.assertTrue(course_path.exists())
        finally:
            chat_path.unlink(missing_ok=True)
            course_path.unlink(missing_ok=True)

    def test_unread_counts_returns_all_new_notifications_after_cursor(self):
        self.register('owner_test','Propriétaire Test',owner=True)
        with campus.app.app_context():
            c=campus.get_db()
            owner=c.execute("SELECT id FROM users WHERE username='owner_test'").fetchone()
            first_id=campus.create_notification(c,owner['id'],'user_event','Première notification','Message 1','/','test-ui:first')
            second_id=campus.create_notification(c,owner['id'],'approval_required','Bot Campus : action requise','Message 2','/admin','test-ui:second')
            third_id=campus.create_notification(c,owner['id'],'announcement','Annonce officielle','Message 3','/announcements','test-ui:third')
            c.commit()
        response=self.client.get(f'/api/unread-counts?after_id={first_id}',headers={'Accept':'application/json'})
        self.assertEqual(response.status_code,200)
        payload=response.get_json()
        self.assertEqual([item['id'] for item in payload['events']],[second_id,third_id])
        self.assertEqual([item['kind'] for item in payload['events']],['approval_required','announcement'])

    def test_announcements_template_only_triggers_one_popup_outside_title(self):
        template=(Path(__file__).resolve().parents[1]/'templates'/'announcements.html').read_text(encoding='utf-8')
        title=re.search(r"\{% block title %\}(.*?)\{% endblock %\}",template,re.S)
        self.assertIsNotNone(title)
        self.assertNotIn('<script',title.group(1).lower())
        self.assertEqual(template.count('window.vcAnnouncementModal('),1)

    def test_source_specific_notification_styles_and_non_intrusive_live_refresh_exist(self):
        base=(Path(__file__).resolve().parents[1]/'templates'/'base.html').read_text(encoding='utf-8')
        css=(Path(__file__).resolve().parents[1]/'static'/'style.css').read_text(encoding='utf-8')
        self.assertIn("function promptLiveRefresh()",base)
        self.assertIn("promptLiveRefresh();",base)
        self.assertNotIn("setTimeout(()=>window.location.reload(),220)",base, 'Live events should not auto-reload the page anymore')
        self.assertIn('.toast-bot{background:',css)
        self.assertIn('.notification-item.notification-source-owner',css)


if __name__=='__main__': unittest.main()
