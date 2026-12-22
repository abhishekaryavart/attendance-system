"""Database regression for successive rebates and receipt snapshots."""

from decimal import Decimal
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.test_step9c_payments import (
    _confirm_post, _create_preview, _h, _provision_9c4_school, step9c_env,
)
from tests.test_step8_billing_and_fees import step8_env, _setup_school_billing_baseline
from tests.test_step9d_family_collection import step9d4_env, _mk_inv, _preview_family, _confirm


@pytest.mark.parametrize('bulk', [False, True])
def test_initial_concession_generation(step8_env, bulk):
    env = step8_env
    _setup_school_billing_baseline(env)
    client = env['client']
    headers = _h(env['tokens']['admin_a'])
    request = {'academic_year_id': env['ay_1'], 'billing_period': 'JUN-2026',
               'issue_date': '2026-06-01', 'include_frequencies': ['MONTHLY'],
               'initial_concession_amount': '500.00', 'initial_concession_reason': 'Approved'}
    request['class_id' if bulk else 'student_id'] = env['cls_1' if bulk else 'stu_1']
    path = '/api/erp/billing/invoices/'
    resp = client.post(path + ('bulk-preview' if bulk else 'preview'), headers=headers, json=request)
    assert resp.status_code == 200, resp.get_json()
    preview = resp.get_json()['data']
    assert preview['candidate_count'] == (3 if bulk else 1)
    assert all(x['total_amount'] == '2500.00' for x in preview['candidates'])
    resp = client.post(path + ('bulk-generate' if bulk else 'generate'), headers=headers,
                       json={'preview_id': preview['preview_id'], 'preview_hash': preview['preview_hash']})
    assert resp.status_code == 201, resp.get_json()
    invoices = resp.get_json()['data']['invoices']
    assert len(invoices) == (3 if bulk else 1)
    assert all(x['total_amount'] == '2500.00' and x['discount_amount'] == '500.00' for x in invoices)


def test_sequential_rebates_and_cashier_restriction(step9c_env):
    env = _provision_9c4_school(step9c_env, seed_ledger=False)
    client = step9c_env["client"]
    platform_headers = _h(step9c_env['tokens']['super_admin'])
    for module in ('BILLING', 'REPORTS'):
        result = client.put(f"/api/erp/platform/schools/{env['sch_id']}/modules/{module}",
                            headers=platform_headers, json={'is_enabled': True})
        assert result.status_code == 200, result.get_json()
    db = step9c_env["app"].extensions["db"]
    invoice = str(uuid.uuid4())
    student = env["stu_1"]
    with db.transaction() as conn, conn.cursor() as cur:
        cur.execute("""INSERT INTO fee_invoices
            (id,school_id,invoice_no,student_id,academic_year_id,enrollment_id,billing_period,
             issue_date,due_date,subtotal_amount,discount_amount,fine_amount,total_amount,
             paid_amount,adjusted_amount,status,created_by)
            SELECT %s,school_id,invoice_no || '-1413',student_id,academic_year_id,enrollment_id,
                   'STEP1413',issue_date,due_date,5000,500,0,4500,0,0,'ISSUED',created_by
            FROM fee_invoices WHERE id=%s""", (invoice, env["inv_curr_2"]))
        cur.execute("""INSERT INTO student_fee_ledger
            (school_id, student_id, academic_year_id, entry_type, direction, amount,
             balance_after, reference_type, reference_id, reference_code, posted_by, posted_at)
            VALUES (%s,%s,%s,'INVOICE_CHARGE','DEBIT',4500,4500,'INVOICE',%s,'TEST-1413',%s,CURRENT_TIMESTAMP)""",
            (env["sch_id"], student, env["ay_curr"], invoice, env["admin_id"]))

    def request(amount, rebate):
        return {"student_id": student, "payment_mode": "CASH", "total_amount": amount,
                "allocations": [{"invoice_id": invoice, "amount": amount}],
                "rebate_entries": [{"invoice_id": invoice, "amount": rebate, "reason": "Approved concession"}]}

    forbidden = client.post('/api/erp/payments/preview', headers=_h(env['tok_cashier']), json=request('2000.00', '300.00'))
    assert forbidden.status_code == 403, forbidden.get_json()
    first = _create_preview(client, env["tok_admin"], request("2000.00", "300.00"))
    r1 = _confirm_post(client, env["tok_admin"], first, idempotency_key="step1413-first")
    assert r1.status_code == 201, r1.get_json()
    with db.connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT payment_snapshot FROM receipts WHERE school_id=%s ORDER BY issued_at DESC LIMIT 1", (env['sch_id'],))
        snapshot = cur.fetchone()[0]
    second = _create_preview(client, env["tok_admin"], request("1500.00", "200.00"))
    r2 = _confirm_post(client, env["tok_admin"], second, idempotency_key="step1413-second")
    assert r2.status_code == 201, r2.get_json()
    with db.connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT subtotal_amount,discount_amount,total_amount,paid_amount,adjusted_amount FROM fee_invoices WHERE id=%s", (invoice,))
        assert cur.fetchone() == tuple(map(Decimal, ('5000', '500', '4500', '3500', '500')))
        cur.execute("SELECT amount FROM fee_adjustments WHERE invoice_id=%s ORDER BY applied_at", (invoice,))
        assert [r[0] for r in cur.fetchall()] == [Decimal('300'), Decimal('200')]
        cur.execute("SELECT balance_after FROM student_fee_ledger WHERE student_id=%s ORDER BY posted_at DESC, id DESC LIMIT 1", (student,))
        assert cur.fetchone()[0] == Decimal('500')
        cur.execute("SELECT payment_snapshot FROM receipts WHERE school_id=%s ORDER BY issued_at", (env['sch_id'],))
        snapshots = [row[0] for row in cur.fetchall()]
        assert len(snapshots) == 2 and snapshots[0] == snapshot
        assert snapshots[0]['allocations'][0]['net_fee_amount'] == '4200.00'
        assert snapshots[1]['allocations'][0]['net_fee_amount'] == '4000.00'
        assert snapshots[1]['allocations'][0]['total_concession_and_rebates'] == '1000.00'

    headers = _h(env['tok_admin'])
    outstanding = client.get(f'/api/erp/payments/students/{student}/outstanding', headers=headers)
    assert outstanding.status_code == 200, outstanding.get_json()
    due = next(row for row in outstanding.get_json()['data']['invoices'] if row['invoice_id'] == invoice)
    assert due['remaining_amount'] == '500.00'
    statement = client.get(f'/api/erp/billing/students/{student}/statement?all_sessions=true', headers=headers)
    assert statement.status_code == 200, statement.get_json()
    entry = next(row for row in statement.get_json()['data']['invoices'] if row['id'] == invoice)
    assert (entry['initial_concession_amount'], entry['rebate_amount'], entry['total_concession_and_rebates'],
            entry['paid_amount'], entry['outstanding_amount']) == ('500.00', '500.00', '1000.00', '3500.00', '500.00')
    assert entry['net_fee_amount'] == '4000.00'
    detail = client.get(f'/api/erp/billing/invoices/{invoice}', headers=headers)
    assert detail.status_code == 200, detail.get_json()
    detail_invoice = detail.get_json()['data']['invoice']
    assert (detail_invoice['net_fee_amount'], detail_invoice['total_concession_and_rebates']) == ('4000.00', '1000.00')
    listing = client.get(f'/api/erp/billing/invoices?student_id={student}', headers=headers)
    assert listing.status_code == 200, listing.get_json()
    listed_invoice = next(row for row in listing.get_json()['data']['invoices'] if row['id'] == invoice)
    assert (listed_invoice['net_fee_amount'], listed_invoice['total_concession_and_rebates']) == ('4000.00', '1000.00')
    daily = client.get('/api/erp/payments/reports/daily', headers=headers)
    assert daily.status_code == 200, daily.get_json()
    assert daily.get_json()['data']['summary']['gross_collection'] == '3500.00'
    history = client.get(f'/api/erp/payments/students/{student}/history', headers=headers)
    assert history.status_code == 200, history.get_json()
    assert sorted(p['total_amount'] for p in history.get_json()['data']['payments']) == ['1500.00', '2000.00']
    report = client.get(f'/api/erp/payments/reports/outstanding?student_id={student}', headers=headers)
    assert report.status_code == 200, report.get_json()
    rows = report.get_json()['data']['items']
    current = next(row for row in rows if row['academic_year_id'] == env['ay_curr'])
    assert (current['initial_concession_amount'], current['rebate_amount'], current['total_concession_and_rebates']) == ('500.00', '500.00', '1000.00')
    dashboard = client.get('/api/erp/payments/dashboard-summary', headers=headers)
    assert dashboard.status_code == 200, dashboard.get_json()
    assert dashboard.get_json()['data']['cards']['total_concessions'] == '1000.00'

    payment1 = r1.get_json()['data']['payment_id']
    payment2 = r2.get_json()['data']['payment_id']
    refund = client.post('/api/erp/payments/refunds', headers=headers, json={
        'payment_id': payment1, 'student_id': student, 'invoice_id': invoice, 'amount': '100.00',
        'refund_mode': 'CASH', 'reason': 'Refund test', 'idempotency_key': 'step1413-refund'})
    assert refund.status_code == 201, refund.get_json()
    refund_id = refund.get_json()['data']['refund']['id']
    approved = client.post(f'/api/erp/payments/refunds/{refund_id}/approve', headers=headers, json={})
    assert approved.status_code == 200, approved.get_json()
    completed = client.post(f'/api/erp/payments/refunds/{refund_id}/complete', headers=headers, json={
        'refund_mode': 'CASH', 'confirmed_refund_paid': True, 'idempotency_key': 'step1413-refund-complete'})
    assert completed.status_code == 200, completed.get_json()
    reversed_payment = client.post(f'/api/erp/payments/{payment2}/reverse', headers=headers, json={
        'reason': 'Reversal test', 'confirmed_accounting_reversal': True, 'idempotency_key': 'step1413-reversal'})
    assert reversed_payment.status_code == 200, reversed_payment.get_json()
    with db.connection() as conn, conn.cursor() as cur:
        cur.execute('SELECT paid_amount, adjusted_amount FROM fee_invoices WHERE id=%s', (invoice,))
        assert cur.fetchone() == (Decimal('1900'), Decimal('500'))
        cur.execute('SELECT payment_snapshot FROM receipts WHERE school_id=%s ORDER BY issued_at', (env['sch_id'],))
        assert [row[0] for row in cur.fetchall()] == snapshots
    cheque = client.post('/api/erp/payments/cheques', headers=headers, json={
        'student_id': student, 'amount': '100.00', 'allocations': [{'invoice_id': invoice, 'amount': '100.00'}],
        'cheque_number': 'STEP1413', 'cheque_date': '2026-12-06', 'bank_name': 'Test Bank', 'idempotency_key': 'step1413-cheque'})
    assert cheque.status_code == 201, cheque.get_json()
    cheque_id = cheque.get_json()['data']['cheque']['payment_id']
    cleared = client.post(f'/api/erp/payments/cheques/{cheque_id}/clear', headers=headers, json={
        'confirmed_cleared': True, 'idempotency_key': 'step1413-cheque-clear'})
    assert cleared.status_code == 200, cleared.get_json()
    with db.connection() as conn, conn.cursor() as cur:
        cur.execute('SELECT paid_amount, adjusted_amount FROM fee_invoices WHERE id=%s', (invoice,))
        assert cur.fetchone() == (Decimal('2000'), Decimal('500'))


def test_family_rebate_tenant_cashier_concurrency_and_replay(step9d4_env):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env['s1'], academic_year_id=env['ay_curr'], amount=Decimal('500.00'))
    i2 = _mk_inv(env, student_id=env['s2'], academic_year_id=env['ay_curr'], amount=Decimal('600.00'))
    payload = {'is_family_payment': True, 'payer_guardian_id': env['g_two'], 'payment_mode': 'CASH',
               'total_amount': '700.00', 'allocations': [
                   {'student_id': env['s1'], 'invoice_id': i1, 'amount': '300.00'},
                   {'student_id': env['s2'], 'invoice_id': i2, 'amount': '400.00'}],
               'rebate_entries': [{'invoice_id': i1, 'amount': '100.00', 'reason': 'Approved'},
                                  {'invoice_id': i2, 'amount': '150.00', 'reason': 'Approved'}]}
    client = env['client']
    assert client.post('/api/erp/payments/preview', headers=_h(env['tokens']['cashier_1']), json=payload).status_code == 403
    assert client.post('/api/erp/payments/preview', headers=_h(env['tokens']['admin_b']), json=payload).status_code in (403, 404)
    token = env['tokens']['admin_a']
    preview = _preview_family(env, token, payload)
    def confirm(_):
        return _confirm(env['app'].test_client(), token, preview, 'rebate-family-race').status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(confirm, range(2)))
    assert sorted(statuses) == [200, 201]
    with env['app'].extensions['db'].connection() as conn, conn.cursor() as cur:
        cur.execute('SELECT invoice_id::text, amount FROM fee_adjustments WHERE invoice_id=ANY(%s::uuid[]) ORDER BY invoice_id', ([i1, i2],))
        assert dict(cur.fetchall()) == {i1: Decimal('100.00'), i2: Decimal('150.00')}
        cur.execute('SELECT id::text, paid_amount, adjusted_amount FROM fee_invoices WHERE id=ANY(%s::uuid[])', ([i1, i2],))
        assert {row[0]: row[1:] for row in cur.fetchall()} == {i1: (Decimal('300'), Decimal('100')), i2: (Decimal('400'), Decimal('150'))}


def test_later_payment_without_rebate_preserves_prior_rebate_snapshot(step9c_env):
    env = _provision_9c4_school(step9c_env)
    client = step9c_env['client']
    invoice = env['inv_curr_2']
    base = {'student_id': env['stu_1'], 'payment_mode': 'CASH', 'total_amount': '100.00',
            'allocations': [{'invoice_id': invoice, 'amount': '100.00'}]}
    first = _create_preview(client, env['tok_admin'], {**base, 'rebate_entries': [
        {'invoice_id': invoice, 'amount': '50.00', 'reason': 'Approved'}]})
    assert _confirm_post(client, env['tok_admin'], first).status_code == 201
    second = _create_preview(client, env['tok_cashier'], base)
    confirmed = _confirm_post(client, env['tok_cashier'], second)
    assert confirmed.status_code == 201, confirmed.get_json()
    with step9c_env['app'].extensions['db'].connection() as conn, conn.cursor() as cur:
        cur.execute('SELECT payment_snapshot FROM receipts WHERE payment_id=%s', (confirmed.get_json()['data']['payment_id'],))
        allocation = cur.fetchone()[0]['allocations'][0]
        assert allocation['previous_rebates_amount'] == '50.00'
        assert allocation['net_fee_amount'] == '450.25'


def test_rebate_rolls_back_with_failed_receipt(step9d4_env, monkeypatch):
    env = step9d4_env
    i1 = _mk_inv(env, student_id=env['s1'], academic_year_id=env['ay_curr'], amount=Decimal('500'))
    i2 = _mk_inv(env, student_id=env['s2'], academic_year_id=env['ay_curr'], amount=Decimal('500'))
    payload = {'is_family_payment': True, 'payer_guardian_id': env['g_two'], 'payment_mode': 'CASH',
               'total_amount': '400.00', 'allocations': [
                   {'student_id': env['s1'], 'invoice_id': i1, 'amount': '200.00'},
                   {'student_id': env['s2'], 'invoice_id': i2, 'amount': '200.00'}],
               'rebate_entries': [{'invoice_id': i1, 'amount': '100.00', 'reason': 'Approved'}]}
    token = env['tokens']['admin_a']
    preview = _preview_family(env, token, payload)
    with env['app'].extensions['db'].connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM student_fee_ledger WHERE reference_type='ADJUSTMENT' AND school_id=%s AND student_id=ANY(%s::uuid[])", (env['sch_a'], [env['s1'], env['s2']]))
        before = cur.fetchone()[0]
    def fail_receipt(*args, **kwargs):
        raise RuntimeError('Simulated receipt failure')
    monkeypatch.setattr(env['app'].extensions['payment_service']._repo, 'create_receipt_record', fail_receipt)
    assert _confirm(env['client'], token, preview).status_code == 500
    with env['app'].extensions['db'].connection() as conn, conn.cursor() as cur:
        cur.execute('SELECT COUNT(*) FROM fee_adjustments WHERE invoice_id=ANY(%s::uuid[])', ([i1, i2],))
        assert cur.fetchone()[0] == 0
        cur.execute('SELECT paid_amount, adjusted_amount FROM fee_invoices WHERE id=ANY(%s::uuid[])', ([i1, i2],))
        assert all(row == (Decimal('0'), Decimal('0')) for row in cur.fetchall())
        cur.execute("SELECT COUNT(*) FROM student_fee_ledger WHERE reference_type='ADJUSTMENT' AND school_id=%s AND student_id=ANY(%s::uuid[])", (env['sch_a'], [env['s1'], env['s2']]))
        assert cur.fetchone()[0] == before
