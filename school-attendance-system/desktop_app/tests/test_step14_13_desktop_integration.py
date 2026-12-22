"""Exercise rendered fee controls and their JavaScript event handlers together."""

import json
import os
import shutil
import subprocess
from html.parser import HTMLParser

import pytest
from desktop_app.tests.test_step14_13h_rebate_visibility import render_payments


ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))


class _Elements(HTMLParser):
    def __init__(self):
        super().__init__()
        self.nodes = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'body' or attrs.get('id') or any(k.startswith('on') for k in attrs):
            self.nodes.append({'tag': tag, 'attrs': attrs})


def test_rendered_controls_and_real_event_handlers(monkeypatch):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js is not available in PATH')
    admin_html = render_payments(monkeypatch, 'TEACHER_ADMIN')
    cashier_html = render_payments(monkeypatch, 'CASHIER')
    assert 'id="cf_rebate_amount"' in admin_html and 'id="cf_apply_rebate_btn"' in admin_html
    assert 'id="cf_rebate_amount"' not in cashier_html and 'id="cf_apply_rebate_btn"' not in cashier_html
    assert 'value="selected"' in admin_html and 'id="gen_stu_search"' in admin_html
    parser = _Elements()
    parser.feed(admin_html)
    harness = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const nodes = JSON.parse(fs.readFileSync(0, 'utf8'));
const elements = {};
for (const node of nodes) {
    const a = node.attrs;
    if (a.id) elements[a.id] = {id:a.id, value:a.value || '', innerHTML:'', textContent:'',
        style:{}, dataset:{}, checked:false, disabled:false, options:[], selectedIndex:0,
        classList:{add(){},remove(){},toggle(){}}};
}
const events = new Map();
for (const node of nodes) for (const [k,v] of Object.entries(node.attrs))
    if (k.startsWith('on')) events.set((node.attrs.id || '') + ':' + k + ':' + v, v);
const eventFor = (id, name) => {
    const found = [...events].find(([k]) => k.startsWith(id + ':' + name + ':'));
    assert(found, 'Missing rendered event ' + id + ':' + name); return found[1];
};
const byHandler = (handler) => {
    const found = [...events.values()].find(v => v === handler);
    assert(found, 'Missing rendered handler ' + handler); return found;
};
const requests = [], confirmations = [], alerts = [];
let allowConfirm = true, periodChecks = [];
const students = [{id:'s1',full_name:'Student One',student_code:'S1'}, {id:'s2',full_name:'Student Two',student_code:'S2'}];
const context = {
    console, Date, Math, Number, String, Array, Set, JSON, URLSearchParams,
    setTimeout: () => 0, clearTimeout(){},
    window: {FEE_MGMT_CFG:{billCaps:{},payCaps:{},paymentModes:[]},
        confirm: (msg) => { confirmations.push(msg); return allowConfirm; },
        showToast: (msg) => alerts.push(msg),
        ErpCentralCache: {search: async ({q}) => ({students:students.filter(s => s.student_code.toLowerCase() === q.toLowerCase())})}},
    document: {body:{dataset:{erpRole:nodes.find(n => n.tag === 'body').attrs['data-erp-role']}}, addEventListener(){},
        getElementById: id => elements[id] || null, querySelector: () => null,
        querySelectorAll: selector => selector === '.gen-multi-bp-chk:checked' ? periodChecks : []},
    fetch: async (url, opts={}) => {
        const body = opts.body ? JSON.parse(opts.body) : null;
        requests.push({url,body});
        const data = url.includes('/payments/preview')
            ? {preview_id:'pay',preview_hash:'hash',total_received_amount:'2000.00',total_allocated_amount:'2000.00',total_rebate_amount:'350.00'}
            : url.includes('/billing/invoices/') ? {preview_id:'bill',preview_hash:'hash',candidate_count:0,candidates:[],skipped:[]}
            : {};
        return {ok:true,status:200,json:async()=>({success:true,data})};
    }
};
context.window.window = context.window;
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), context);
context.FeeUI = context.window.FeeUI;
const ui = context.FeeUI, fire = (id, type) => vm.runInContext(eventFor(id,type), context);
const click = handler => vm.runInContext(byHandler(handler), context);
const e = id => { assert(elements[id], 'Missing rendered element ' + id); return elements[id]; };

// All FeeUI calls in the newly introduced static controls must be exported.
for (const id of ['cf_rebate_amount','cf_rebate_reason','cf_apply_rebate_btn','gen_initial_concession','gen_initial_concession_reason','gen_cls','gen_sec']) {
    const node = nodes.find(n => n.attrs.id === id);
    assert(node, 'Missing node ' + id);
    for (const handler of Object.entries(node.attrs).filter(([k])=>k.startsWith('on')).map(([,v])=>v))
        for (const [,method] of handler.matchAll(/FeeUI\.([A-Za-z0-9_]+)\s*\(/g)) assert.strictEqual(typeof ui[method], 'function', method);
}

(async () => {
    ui.state.collectStudents = [{student_id:'s1',invoices:[{invoice_id:'i1',invoice_no:'INV1',remaining_amount:'4500.00'}]}];
    ui.state.siblingIdsSelected = new Set(['s1']);
    ui.state.allocMap = {i1:'2000.00'};
    e('cf_mode').value='CASH'; e('cf_total_received').value='2000.00'; e('cf_payer').value='Parent';
    e('cf_rebate_amount').value='300.00'; e('cf_rebate_reason').value='First';
    ui.state.allocMap = {}; fire('cf_apply_rebate_btn','onclick'); assert.strictEqual(Object.keys(ui.state.rebateMap).length,0);
    ui.state.allocMap = {i1:'2000.00'};
    e('cf_rebate_invoice').value='i1';
    ui.state.preview={old:true}; fire('cf_rebate_amount','oninput'); assert.strictEqual(ui.state.preview,null);
    fire('cf_apply_rebate_btn','onclick');
    assert.strictEqual(ui.state.rebateMap.i1.amount,'300.00');
    e('cf_rebate_amount').value='50.00'; e('cf_rebate_reason').value='Second'; fire('cf_apply_rebate_btn','onclick');
    assert.strictEqual(ui.state.rebateMap.i1.amount,'350.00'); assert.strictEqual(ui.state.rebateMap.i1.reason,'First; Second');
    e('cf_rebate_amount').value='0.001'; e('cf_rebate_reason').value='Invalid'; fire('cf_apply_rebate_btn','onclick');
    assert.strictEqual(ui.state.rebateMap.i1.amount,'350.00');
    e('cf_rebate_amount').value='10'; e('cf_rebate_reason').value=''; fire('cf_apply_rebate_btn','onclick');
    assert.strictEqual(ui.state.rebateMap.i1.amount,'350.00');
    await fire('cf_preview_btn','onclick');
    const payment = requests.filter(r=>r.url.endsWith('/payments/preview')).at(-1);
    assert.deepStrictEqual(JSON.parse(JSON.stringify(payment.body.rebate_entries)),[{invoice_id:'i1',amount:'350.00',reason:'First; Second'}]);
    assert.strictEqual(payment.body.allocations[0].invoice_id,'i1');
    e('cf_mode').value='CHEQUE'; const chequeCount=requests.filter(r=>r.url.endsWith('/payments/preview')).length;
    await fire('cf_preview_btn','onclick'); assert.strictEqual(requests.filter(r=>r.url.endsWith('/payments/preview')).length,chequeCount);
    assert(alerts.some(s=>s.includes('different payment mode'))); e('cf_mode').value='CASH';
    context.document.body.dataset.erpRole='CASHIER'; e('cf_rebate_amount').value='10'; e('cf_rebate_reason').value='No';
    fire('cf_apply_rebate_btn','onclick'); assert.strictEqual(ui.state.rebateMap.i1.amount,'350.00');
    const beforeCashier=requests.filter(r=>r.url.endsWith('/payments/preview')).length;
    await fire('cf_preview_btn','onclick'); assert.strictEqual(requests.filter(r=>r.url.endsWith('/payments/preview')).length,beforeCashier);
    context.document.body.dataset.erpRole='TEACHER_ADMIN';

    // Selecting a bill initially allocates its full balance. Rebates reduce that
    // allocation, and typed payments are subsequently allocated against net due.
    ui.state.rebateMap={}; ui.state.allocMap={};
    ui.toggleInvoiceAlloc('i1','4500.00',true);
    assert.strictEqual(e('cf_rebate_invoice').value,'i1');
    e('cf_rebate_amount').value='300'; e('cf_rebate_reason').value='Approved'; fire('cf_apply_rebate_btn','onclick');
    assert.strictEqual(ui.state.allocMap.i1,'4200.00');
    assert(e('cf_alloc_summary_bar').innerHTML.includes('Rebate:'));
    assert(e('cf_alloc_summary_bar').innerHTML.includes('300.00'));
    e('cf_total_received').value='2000'; fire('cf_total_received','oninput');
    assert.strictEqual(ui.state.allocMap.i1,'2000.00'); assert(e('cf_alloc_summary_bar').innerHTML.includes('2200.00'));
    await fire('cf_preview_btn','onclick');
    const firstPayment=requests.filter(r=>r.url.endsWith('/payments/preview')).at(-1);
    assert.strictEqual(firstPayment.body.allocations[0].amount,'2000.00');
    assert.strictEqual(firstPayment.body.rebate_entries[0].amount,'300.00');
    // A new collection uses the server's refreshed, partially paid balance.
    ui.state.rebateMap={}; ui.state.allocMap={}; ui.state.collectStudents[0].invoices[0].remaining_amount='2200.00';
    ui.toggleInvoiceAlloc('i1','2200.00',true);
    e('cf_rebate_amount').value='200'; e('cf_rebate_reason').value='Second payment'; fire('cf_apply_rebate_btn','onclick');
    assert.strictEqual(ui.state.allocMap.i1,'2000.00');
    e('cf_total_received').value='1500'; fire('cf_total_received','oninput');
    assert.strictEqual(ui.state.allocMap.i1,'1500.00'); assert(e('cf_alloc_summary_bar').innerHTML.includes('500.00'));
    await fire('cf_preview_btn','onclick');
    const secondPayment=requests.filter(r=>r.url.endsWith('/payments/preview')).at(-1);
    assert.strictEqual(secondPayment.body.allocations[0].amount,'1500.00');
    assert.strictEqual(secondPayment.body.rebate_entries[0].amount,'200.00');
    ui.state.collectStudents.push({student_id:'s2',student_name:'Sibling',invoices:[{invoice_id:'i2',invoice_no:'INV2',remaining_amount:'1000.00'}]});
    ui.state.siblingIdsSelected.add('s2'); ui.toggleInvoiceAlloc('i2','1000.00',true);
    e('cf_rebate_invoice').value='i2'; e('cf_rebate_amount').value='100'; e('cf_rebate_reason').value='Sibling';
    fire('cf_apply_rebate_btn','onclick');
    assert.strictEqual(ui.state.rebateMap.i1.amount,'200.00'); assert.strictEqual(ui.state.rebateMap.i2.amount,'100.00');
    assert.strictEqual(ui.state.allocMap.i2,'900.00');

    e('gen_ay').value='ay'; e('gen_period').value='2026-12'; e('gen_period').options=[{dataset:{bpId:'bp',dueDate:'2026-12-31'}}];
    e('gen_issue').value='2026-12-01'; e('gen_due').value='2026-12-31';
    e('gen_initial_concession').value='500.00'; e('gen_initial_concession_reason').value='Approved';
    ui.state.master.classes=[{id:'class1',name:'Class One'}]; ui.state.master.sections=[{id:'sec1',name:'Section A',class_id:'class1'}];
    ui.state.billPeriods=[{id:'bp',academic_year_id:'ay',period_code:'2026-12',is_active:true}];
    const preview = async () => { await click('FeeUI.previewInvoiceGen()'); return requests.filter(r=>r.url.includes('/billing/invoices/') && r.body).at(-1); };

    e('gen_mode').value='single'; fire('gen_mode','onchange');
    e('gen_stu_search').value='S1'; await fire('gen_stu_search','oninput');
    let picked = e('gen_picker_drop').innerHTML.match(/onclick="(FeeUI\.pickGenStudent\('[^']+'\))"/);
    assert(picked, 'Picker must render a real student selection handler'); vm.runInContext(picked[1],context);
    let req = await preview(); assert.strictEqual(req.body.student_id,'s1'); assert.strictEqual(req.body.initial_concession_amount,'500.00');

    e('gen_mode').value='selected'; fire('gen_mode','onchange');
    const noSelection=requests.filter(r=>r.url.includes('/billing/invoices/') && r.body).length;
    await preview(); assert.strictEqual(requests.filter(r=>r.url.includes('/billing/invoices/') && r.body).length,noSelection);
    for (const code of ['S1','S2']) {
        e('gen_stu_search').value=code; await fire('gen_stu_search','oninput');
        picked=e('gen_picker_drop').innerHTML.match(/onclick="(FeeUI\.pickGenStudent\('[^']+'\))"/);
        assert(picked); vm.runInContext(picked[1],context);
    }
    assert(e('gen_stu_selected_badge').innerHTML.includes('Student One'));
    const removal=e('gen_stu_selected_badge').innerHTML.match(/onclick="(FeeUI\.removeGenSelectedStudent\('s2'\))"/);
    assert(removal); vm.runInContext(removal[1],context);
    req=await preview(); assert.deepStrictEqual(JSON.parse(JSON.stringify(req.body.student_ids)),['s1']);
    assert(confirmations.at(-1).includes('Student One'));

    e('gen_mode').value='bulk'; fire('gen_mode','onchange'); e('gen_cls').value='class1';
    req=await preview(); assert.strictEqual(req.body.class_id,'class1'); assert.strictEqual(req.body.student_ids,undefined);
    assert(confirmations.at(-1).includes('Class One'));
    e('gen_mode').value='section'; fire('gen_mode','onchange'); e('gen_cls').value='class1'; e('gen_sec').value='sec1';
    req=await preview(); assert.strictEqual(req.body.class_id,'class1'); assert.strictEqual(req.body.section_id,'sec1');
    assert(confirmations.at(-1).includes('Section A'));
    allowConfirm=false; const before=requests.filter(r=>r.url.includes('/billing/invoices/') && r.body).length;
    await preview(); assert.strictEqual(requests.filter(r=>r.url.includes('/billing/invoices/') && r.body).length,before);
    allowConfirm=true; periodChecks=[{value:'2026-11',dataset:{}},{value:'2026-12',dataset:{}}];
    await preview(); assert.strictEqual(requests.filter(r=>r.url.includes('/billing/invoices/') && r.body).length,before);
    assert(alerts.some(s=>s.includes('exactly one billing period')));
    periodChecks=[]; e('gen_mode').value='all'; fire('gen_mode','onchange'); await preview();
    assert.strictEqual(requests.filter(r=>r.url.includes('/billing/invoices/') && r.body).length,before);
    ui.state.lastInvGen={data:{}}; fire('gen_initial_concession_reason','oninput'); assert.strictEqual(ui.state.lastInvGen,null);
    console.log('INTEGRATION_OK');
})().catch(e=>{console.error(e);process.exit(1)});
'''
    result = subprocess.run([node, '-e', harness, os.path.join(ROOT, 'desktop_app', 'static', 'js', 'erp_fee_management.js')],
                            input=json.dumps(parser.nodes), capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'INTEGRATION_OK' in result.stdout
