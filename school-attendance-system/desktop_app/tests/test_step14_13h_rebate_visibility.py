"""Exercise the real payments page and its role/capability context offline."""

import pytest

from desktop_app.erp_cache import ERPCentralCache
from desktop_app.erp_client import erp_client
from desktop_app.main import app


def render_payments(monkeypatch, role, read_only=False):
    monkeypatch.setattr(erp_client, 'fetch_effective_access', lambda **kwargs: {})
    monkeypatch.setattr(erp_client, 'fetch_readiness', lambda: {})
    monkeypatch.setattr(erp_client, 'get_cache_scope', lambda: ('test', 'test'))
    monkeypatch.setattr(ERPCentralCache, 'is_stage1_fresh', lambda scope: True)
    monkeypatch.setattr(ERPCentralCache, 'get_status', lambda scope: {})
    app.config['TESTING'] = True
    with app.test_client() as client:
        with client.session_transaction() as session:
            session['role'] = role
            session['school_id'] = 'test-school'
            session['erp_jwt'] = 'test-token'
            session['admin_user'] = {'username': 'test'}
            session['erp_access'] = {'subscriptions': {'ERP': {
                'is_valid': True,
                'effective_status': 'GRACE' if read_only else 'ACTIVE',
                'grace_policy': 'READ_ONLY' if read_only else None,
            }}}
        response = client.get('/erp/payments')
        assert response.status_code == 200
        return response.get_data(as_text=True)


@pytest.mark.parametrize('role,read_only,visible', [
    ('TEACHER_ADMIN', False, True),
    ('CASHIER', False, False),
    ('TEACHER_ADMIN', True, False),
])
def test_payments_page_rebate_visibility(monkeypatch, role, read_only, visible):
    html = render_payments(monkeypatch, role, read_only)
    assert f'data-erp-role="{role}"' in html
    assert ('id="cf_rebate_amount"' in html) is visible
    assert ('id="cf_rebate_invoice"' in html) is visible
    if visible:
        assert html.index('Additional Rebate / Discount') < html.index('Amount Received (INR)')
        assert 'FeeUI.applyRebateToSelectedInvoice()' in html
        assert '"rebate_authorize": true' in html
    else:
        assert 'id="cf_apply_rebate_btn"' not in html
