# The UI follows Upload, Review setup, and Results. Streamlit reruns the script after
# interactions, so session_state owns the staged file, valid working configuration, selected
# result and notices. Persistent operations always go through Platform; preview rendering never
# writes accepted events.

"""Guided import experience. Advanced engineering tools live beside their results."""
from __future__ import annotations

import io
import json
import zipfile

import pandas as pd
import plotly.express as px
import streamlit as st
import yaml

from ops_onboard.db import ROOT
from ops_onboard.domain import BASE_FIELDS, CANONICAL_FIELDS, REQUIRED, STATUSES, CustomerConfig, digest
from ops_onboard.ingestion import normalize
from ops_onboard.service import Platform
from ops_onboard.workflow import HELP, LABELS, OUTCOMES, customer_slug, prepare


# Cache one service factory per Streamlit process rather than rebuilding the database engine on
# each widget interaction. Demo initialization is idempotent and preserves existing imports.
@st.cache_resource
def platform():
    service = Platform()
    service.initialize(demo=True)
    return service

# Set the workflow step and rerun so the next screen is rendered from current session state.
# Staged input remains available when the user returns to review.
def navigate(step):
    st.session_state.step = step
    st.rerun()

# Store a one-use success message across a rerun. The refreshed screen reads persisted evidence
# instead of showing stale counters after a write.
def notify(message):
    st.session_state.flash = message
    st.rerun()

# Create a customer/file-specific draft with the active setup version or version zero for a new
# airline. This prepares a preview only; registration happens when approved import succeeds.
def stage(service, content, filename, cid, name):
    existing = {c['id'] for c in service.customers()}
    config, version = service.config(cid) if cid in existing else (None, 0)
    draft = prepare(content, filename, cid, config)
    draft.update(name=name.strip(), version=version, config=config.model_dump(mode='json') if config else None)
    st.session_state.draft = draft

# Make directory upload the primary entry point and examples optional. Resolve customer
# identity, preserve a staged source, show its preview, and provide secondary history/comparison
# access. A signature prevents ordinary widget reruns from repeatedly replacing the engineer's
# working draft.
def upload(service, names):
    st.title('Airline data integration')
    st.write('Upload a file, review how its fields translate, and see exactly what imported or needs fixing.')
    mode = st.radio('Who is this file for?', ['Existing airline', 'Add an airline'], horizontal=True)
    if mode == 'Existing airline':
        preferred = st.session_state.get('result_customer')
        cid = st.selectbox('Airline', list(names), index=list(names).index(preferred) if preferred in names else 0, format_func=names.get)
        name = names[cid]
        st.caption('Saved setup is reused and remains editable before import.')
    else:
        name = st.text_input('Airline name', placeholder='For example, Cedar Air', max_chars=100)
        cid = customer_slug(name)
        st.caption('Airline creation occurs after setup approval and successful import.')
    valid = bool(name.strip()) and (mode == 'Existing airline' or cid not in names)
    if mode == 'Add an airline' and cid in names:
        st.warning('This airline already exists. Select Existing airline to use its saved setup.')
    # The generation counter replaces the uploader widget after a completed or
    # cleared import. Customer identity in the key keeps airline selections isolated.
    file = st.file_uploader('Operations file upload', type=['csv', 'json'], key=f"file_{cid}_{st.session_state.upload_generation}", help='File selection supports directory browsing and drag-and-drop. UTF-8 CSV or JSON, up to 5 MB and 10,000 records.')
    st.caption('CSV or JSON · Up to 5 MB / 10,000 records · Processed on this computer')
    if file and valid:
        signature = digest([cid, file.name, file.getvalue().hex()])
        if st.session_state.get('upload_signature') != signature:
            try:
                stage(service, file.getvalue(), file.name, cid, name)
                st.session_state.upload_signature = signature
            except ValueError as exc:
                st.session_state.pop('draft', None)
                st.error(f"File parsing failed. {exc}")
    with st.expander('Try an example instead'):
        st.caption('Optional fictional datasets support existing-airline imports and new airline setup.')
        paths = {p.name: p for p in sorted((ROOT / 'samples').glob('*')) if p.suffix in ('.json', '.csv')}
        labels = {'alpha_clean.json':'Alpha · clean JSON', 'bravo_clean.csv':'Bravo · clean CSV', 'alpha_operations.json':'Alpha · JSON with sample problems', 'bravo_operations.csv':'Bravo · CSV with sample problems', 'alpha_recovery.json':'Alpha · corrections and missing flight', 'bravo_recovery.csv':'Bravo · corrections and missing flight', 'unfamiliar.json':'Unfamiliar fields · mapping practice', 'alpha_mapping_v1.json':'Alpha · alternate gate, first event', 'alpha_mapping_v2.json':'Alpha · alternate gate, second event'}
        filename = st.selectbox('Example file', list(paths), format_func=lambda n: labels.get(n, n))
        if st.button('Use this example', disabled=not valid):
            stage(service, paths[filename].read_bytes(), filename, cid, name)
            st.rerun()
    draft = st.session_state.get('draft')
    if valid and draft and draft['customer_id'] == cid:
        draft['name'] = name.strip()
        with st.container(border=True):
            st.subheader(draft['filename'])
            st.caption(f"{len(draft['rows']):,} records · {draft['format'].upper()} · For {name}")
            st.dataframe(pd.DataFrame([r for r in draft['rows'][:5] if isinstance(r, dict)]), hide_index=True, width='stretch')
            if draft['profile']['malformed_records']:
                st.warning('Some entries are malformed. They will be reported individually; valid rows can still import.')
            if st.button('Continue to review', type='primary'):
                if cid in names and service.config(cid)[1] != draft['version']:
                    stage(service,draft['content'],draft['filename'],cid,name)
                navigate('Review setup')
            if st.button('Clear selected file'):
                st.session_state.pop('draft',None)
                st.session_state.pop('upload_signature',None)
                st.session_state.upload_generation += 1
                st.rerun()
    else:
        st.button('Continue to review', disabled=True)
        st.caption('Choose an airline and upload a file, or load an example, to continue.')
    # History and comparison are secondary entry points, not steps the user must
    # complete. Both read persisted evidence rather than simulated dashboard metrics.
    with st.expander('Previous imports & airline comparison'):
        history_cid = st.selectbox('View airline history', list(names), format_func=names.get)
        data = service.snapshot(history_cid)
        if data['runs']:
            run = st.selectbox('Previous import', data['runs'], format_func=lambda r: f"{r['filename']} · {r['created_at'][:16]} · Import #{r['id']}")
            if st.button('View these results'):
                st.session_state.result_customer = history_cid
                st.session_state.result_run = run['id']
                navigate('Results')
        else:
            st.info('No files have been imported for this airline yet.')
        comparison = []
        for cid, name in names.items():
            cfg, _ = service.config(cid)
            ready = service.readiness(cid)
            comparison.append({'Airline': name, 'Format': cfg.source_format.upper(), 'Timezone': cfg.timezone, 'Saved events': ready['accepted_events'], 'Review status': ready['status'].replace('_',' ')})
        st.dataframe(comparison, hide_index=True, width='stretch')
        st.caption('Every airline uses the same processing engine with its own saved setup.')

# Present a canonical field as an understandable label with source-column choices, help, and
# real sample values. Keep an absent saved column visible with a warning instead of silently
# discarding the approved mapping.
def field_control(target, draft):
    previous = draft['mappings'].get(target, 'Skip this field')
    choices = ['Skip this field'] + draft['fields']
    if previous not in choices:
        choices.append(previous)
    selected = st.selectbox(LABELS[target] + (' · required' if target in BASE_FIELDS else ''), choices, index=choices.index(previous), key=f"map_{draft['key']}_{target}", help=HELP[target])
    st.caption(HELP[target])
    samples = next((field['samples'] for field in draft['profile']['fields'] if field['source_field'] == selected), '')
    if samples:
        st.caption('Example values: ' + samples)
    if selected != 'Skip this field' and selected not in draft['fields']:
        st.caption(f"Saved column '{selected}' is absent. Records requiring it will need correction.")
    return selected

# Review each observed operation/status code explicitly. Preserve saved translations not
# represented in this file; leave unverified values unmapped so ingestion can explain them as
# unknown. Widget keys include the source column to avoid carrying choices to a different
# mapping.
def translations(label, source, draft, saved, options):
    values = sorted({r.get(source).strip() for r in draft['rows'] if isinstance(r, dict) and isinstance(r.get(source), str) and r.get(source).strip()})
    result = dict(saved)
    for value in values:
        choices = ['Report as unknown', *options]
        initial = saved.get(value, value if value in options else 'Report as unknown')
        selected = st.selectbox(f'{label}: {value}', choices, index=choices.index(initial) if initial in choices else 0, key=f"meaning_{draft['key']}_{label}_{source}_{digest(value)[:12]}", format_func=lambda s: s.replace('_',' ').title())
        if selected == 'Report as unknown':
            result.pop(value, None)
        else:
            result[value] = selected
    return result

# Assemble field mappings, code meanings, time policy and advanced cleanup into one validated
# candidate. Keep valid edits in the draft, preview one record without persistence, and require
# explicit acknowledgment before the atomic setup/import/check operation.
def review(service):
    draft = st.session_state.get('draft')
    if not draft:
        navigate('Upload')
    st.title('Source mapping review')
    st.caption(f"{draft['name']} / {draft['filename']} / {len(draft['rows'])} records")
    st.write('Source columns map to the shared fields below. Activity meanings, time settings and converted values are available for review before import.')
    # Resume a valid working draft before falling back to persisted setup or the
    # new-customer defaults. This keeps edits when users move back and forth.
    base = draft.get('working') or draft['config'] or {'customer_id':draft['customer_id'], 'name':draft['name'], 'source_format':draft['format'], 'mappings':{}, 'event_types':{}, 'statuses':{}, 'aliases':{}, 'timezone':'UTC', 'timestamp_format':None, 'require_timezone':True, 'strict_references':True, 'flight_rewrites':[]}
    selected = {}
    cols = st.columns(2)
    for index, target in enumerate(f for f in CANONICAL_FIELDS if f in BASE_FIELDS):
        with cols[index % 2]:
            selected[target] = field_control(target, draft)
    with st.expander('Flight, baggage, gate, vehicle & mission fields', expanded=not bool(draft['config'])):
        st.caption('Required for activities that use them. For example, a baggage scan needs a flight identifier and a bag identifier.')
        for target in CANONICAL_FIELDS:
            if target not in BASE_FIELDS:
                selected[target] = field_control(target, draft)
    mappings = {k:v for k,v in selected.items() if v != 'Skip this field'}
    with st.expander('Why these suggestions? / File profile'):
        st.caption('Names, aliases, types and sample patterns support these suggestions. Scores rank evidence; they are not probabilities. Setup is saved only after approval.')
        st.caption(f"{draft['profile']['records']} source records · {draft['profile']['exact_duplicate_rows']} exact duplicate rows · {draft['profile']['malformed_records']} malformed entries")
        st.dataframe(draft['profile']['fields'], hide_index=True, width='stretch')
        field = st.selectbox('Explain a source field', draft['fields']) if draft['fields'] else None
        suggestion = next((s for s in draft['profile']['suggestions'] if s['source_field'] == field), None)
        if suggestion:
            st.dataframe(suggestion['candidates'], hide_index=True, width='stretch')
            for warning in suggestion['warnings']:
                st.warning(warning)
    unknown = any(isinstance(r, dict) and any(not isinstance(r.get(mappings.get(field)),str) or r.get(mappings.get(field)) not in base[dictionary] for field,dictionary in [('event_type','event_types'),('status','statuses')]) for r in draft['rows'])
    # Field discovery does not establish business meanings. Open this review
    # automatically for unfamiliar values and preserve explicit unknown outcomes.
    with st.expander('Activity types & status meanings', expanded=unknown):
        st.caption("Each source code requires an explicit meaning. 'Report as unknown' retains unverified values as validation errors under Needs correction.")
        types = translations('Activity', mappings.get('event_type'), draft, base['event_types'], list(REQUIRED))
        statuses = translations('Status', mappings.get('status'), draft, base['statuses'], sorted(set().union(*STATUSES.values())))
    with st.expander('Time format & timezone', expanded=not bool(draft['config']) or draft['format'] != base['source_format']):
        st.caption('Offset-aware timestamps convert directly to UTC. For local times, choose the timezone where the activity was recorded.')
        formats = {'ISO 8601 · 2026-10-20T14:00:00Z':None, 'Day/month/year · 20/10/2026 09:00:00':'%d/%m/%Y %H:%M:%S', 'Year-month-day · 2026-10-20 09:00:00':'%Y-%m-%d %H:%M:%S', 'Custom format':'custom'}
        initial = next((k for k,v in formats.items() if v == base.get('timestamp_format')), 'Custom format')
        choice = st.selectbox('Time format', list(formats), index=list(formats).index(initial), key=f"time_{draft['key']}")
        fmt = formats[choice]
        if fmt == 'custom':
            fmt = st.text_input('Custom timestamp pattern', value=base.get('timestamp_format') or '%d/%m/%Y %H:%M:%S', help='%d day, %m month, %Y year, %H hour, %M minute, %S second, %z offset.', key=f"custom_{draft['key']}")
        local = st.checkbox('Times without an offset are local times', value=not base.get('require_timezone',True), key=f"local_{draft['key']}")
        zone = st.text_input('Local timezone', value=base.get('timezone','UTC'), disabled=not local, key=f"zone_{draft['key']}")
        st.caption('Use a timezone such as America/Chicago or Europe/London. Ambiguous daylight-saving times need an explicit offset.')
    with st.expander('Advanced setup · aliases & identifier rules'):
        st.caption('Only needed for fallback column names or flight identifier cleanup. Saved rules are preserved by default.')
        aliases = st.text_area('Fallback source-column names (YAML)', yaml.safe_dump(base.get('aliases',{})), key=f"aliases_{draft['key']}")
        rewrites = st.text_area('Flight identifier cleanup rules (YAML)', yaml.safe_dump(base.get('flight_rewrites',[])), key=f"rewrite_{draft['key']}")
        st.caption("Example: pattern: '[ -]' with replacement: '' removes spaces and hyphens. Rules run in order.")
        strict = st.checkbox('Require related flight, vehicle and mission records', value=base.get('strict_references',True), key=f"strict_{draft['key']}", help='Recommended. Records wait for missing related data and can be retried later. Disabling this blocks technical review readiness.')
    # Validate a complete candidate before enabling the write action. Preview
    # findings are record-level evidence; setup errors prevent starting the import.
    errors = []
    candidate = None
    missing_base = BASE_FIELDS - mappings.keys()
    if missing_base:
        errors.append('Choose columns for: ' + ', '.join(LABELS[f] for f in sorted(missing_base)))
    if not types or not statuses:
        errors.append('Select at least one verified activity meaning and one status meaning in Activity types & status meanings.')
    if len(mappings.values()) != len(set(mappings.values())):
        errors.append('Each source column can map to only one field. Review the repeated column selections.')
    if not errors:
        try:
            candidate = CustomerConfig.model_validate(base | {'name':draft['name'], 'source_format':draft['format'], 'mappings':mappings, 'event_types':types, 'statuses':statuses, 'timestamp_format':fmt, 'timezone':zone, 'require_timezone':not local, 'aliases':yaml.safe_load(aliases), 'flight_rewrites':yaml.safe_load(rewrites), 'strict_references':strict})
            draft['working'] = candidate.model_dump(mode='json')
            draft['mappings'] = dict(mappings)
            if candidate.coverage()['missing']:
                errors.append('Choose the activity-specific fields: ' + ', '.join(LABELS[f] for f in candidate.coverage()['missing']))
        except (ValueError, yaml.YAMLError) as exc:
            errors.append('Check the time settings or advanced rules: ' + str(exc))
    # Pure normalization cannot check database dependencies. Explain that boundary
    # so a clean preview is not mistaken for proof the entire import will pass.
    st.subheader('Preview before importing')
    st.caption('Nothing is saved yet. This checks individual values; related-record checks happen during import.')
    if candidate:
        row = st.selectbox('Preview source record', range(min(len(draft['rows']),50)), format_func=lambda i:f'Record {i+1}')
        converted, findings = normalize(draft['rows'][row],candidate)
        a,b = st.columns(2)
        a.write('**Source record**')
        a.json(draft['rows'][row])
        b.write('**Converted record**')
        if converted:
            b.json(converted)
        else:
            for finding in findings:
                b.warning(finding.message)
            st.caption('This record needs correction. File processing can continue; failed records appear in Results.')
    for error in errors:
        st.error(error)
    # This acknowledgment is the approval boundary for the selected file/setup.
    # Changing files generates different widget keys and a new review decision.
    approved = st.checkbox('Mappings, activity meanings, and time settings reviewed.', key=f"approve_{draft['key']}")
    st.caption('Save setup and import saves reusable airline rules, processes this file, and runs integration checks. Existing accepted records are never overwritten.')
    a,b = st.columns([1,2])
    if a.button('Back to upload'):
        navigate('Upload')
    if b.button('Save setup and import', type='primary', disabled=bool(errors) or candidate is None or not approved, width='stretch'):
        try:
            with st.spinner('Importing records and checking the integration…'):
                report = service.import_reviewed(candidate,draft['version'],draft['content'],draft['filename'])
            st.session_state.result_customer = draft['customer_id']
            st.session_state.result_run = report['id']
            st.session_state.pop('draft',None)
            st.session_state.upload_generation += 1
            st.session_state.pop('upload_signature',None)
            navigate('Results')
        except ValueError as exc:
            st.error(str(exc))
    if not approved and not errors:
        st.caption('Check the review acknowledgment to enable import.')

# Build a local in-memory ZIP instead of scattering export controls. The selected run/report and
# its source records are import-specific; diagnostics, accepted inventory, readiness, active
# setup and latest checks cover the whole airline, as explained by the download help.
def bundle(service,data,run_id):
    output = io.BytesIO()
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('readiness.md',service.report(data['readiness']['customer_id']))
        for name,value in [('import',next(r for r in data['runs'] if r['id']==run_id)),('source-records',[r for r in data['records'] if r['run_id']==run_id]),('diagnostics',data['issues']),('certification',data['certifications'][0] if data['certifications'] else {}),('accepted-events',data['events'])]:
            archive.writestr(name+'.json',json.dumps(value,indent=2))
        archive.writestr('airline-setup.yaml',yaml.safe_dump(data['config'],sort_keys=False))
    return output.getvalue()

# Show current outcomes for the selected import and actionable evidence for each issue.
# Dependency retry and technical checks use the wider airline scope. Expanded sections retain
# source trace, check history, event coverage and versioned advanced settings without
# interrupting the main workflow.
def results(service,names):
    cid = st.session_state.get('result_customer')
    if not cid:
        navigate('Upload')
    data = service.snapshot(cid)
    run_id = st.session_state.result_run
    run = next(r for r in data['runs'] if r['id']==run_id)
    records = [r for r in data['records'] if r['run_id']==run_id]
    ready = data['readiness']
    st.title('Import results')
    st.caption(f"{names[cid]} / {run['filename']} / Import #{run_id} · Setup v{run['config_version']}")
    st.write('Records requiring attention are listed below. Additional files reuse the saved airline setup.')
    cols = st.columns(3)
    outcomes = ['accepted','duplicate','rejected','unresolved','conflict']
    if any(r['outcome'] == 'superseded' for r in records):
        outcomes.append('superseded')
    for n,outcome in enumerate(outcomes):
        cols[n%3].metric(OUTCOMES[outcome],sum(r['outcome']==outcome for r in records))
    st.caption('Counts reflect this import’s current outcomes, including later recovery. Already imported means the event is saved; no additional copy was created.')
    a,b = st.columns(2)
    if a.button('Import another file',type='primary',width='stretch'):
        navigate('Upload')
    b.download_button('Download results',bundle(service,data,run_id),f'{cid}_import_{run_id}.zip','application/zip',width='stretch',help="ZIP: this import's source records/report plus airline-wide accepted events, diagnostics, latest checks, readiness and saved setup.")
    # Recovery has airline scope because dependencies can arrive in later files.
    # The banner states that scope explicitly when viewing one historical import.
    if ready['pending_records']:
        waiting = ready['pending_records']
        st.info(f"{waiting} {'record is' if waiting == 1 else 'records are'} waiting for a flight, vehicle or mission. Upload the missing information, then retry.")
        if st.button('Retry waiting records'):
            result = service.reconcile(cid)
            service.certify(cid)
            notify(f"Recovered {result['accepted']} records; {result['remaining']} still need related information. Integration checks refreshed.")
    # Separate actions from trace details while keeping both close to the result.
    # A reviewed exception records judgment; it does not change a failed source row.
    attention,record_tab = st.tabs(['Needs attention','Imported & source records'])
    with attention:
        scope = st.radio('Show issues from',['This import','All airline imports'],horizontal=True)
        closed = st.checkbox('Include resolved and reviewed issues')
        issues = [i for i in data['issues'] if (scope!='This import' or i['run_id']==run_id) and (closed or i['state']=='open')]
        if not issues:
            st.success('No open issues in this selection. Integration checks below include the airline’s full history.')
        for issue in issues:
            record = next((r for r in data['records'] if r['id']==issue['record_id']),None)
            label = f"Record {record['row']}" if record else 'File setup'
            with st.expander(f"{label} · {issue['category'].replace('_',' ').title()} · {issue['state']}"):
                st.write('**What happened:** '+issue['message'])
                st.info('Next step: '+issue['action'])
                st.caption(f"Import #{issue['run_id']} · {issue['severity']} · Fields: {', '.join(issue['source_fields'])}")
                st.write('Possible explanations: '+' '.join(issue['possible_causes']))
                if record:
                    st.json(record['payload'])
                if issue['resolution']:
                    st.caption('Review note: '+issue['resolution'])
                elif record and record['outcome']=='unresolved':
                    st.caption('Upload the related records and use Retry waiting records above. A review note cannot clear this dependency.')
                else:
                    with st.form(f"exception_{cid}_{issue['id']}"):
                        note = st.text_area('Review an exception',help='Explain why this issue can be excluded. At least 12 characters. This does not repair the source record.')
                        if st.form_submit_button('Save review note'):
                            try:
                                service.disposition(cid,issue['id'],note)
                                notify('Review recorded. Refresh integration checks below to update the assessment.')
                            except ValueError as exc:
                                st.error(str(exc))
    with record_tab:
        outcome = st.selectbox('Record outcome',['All', *list(OUTCOMES)],format_func=lambda v:OUTCOMES.get(v,v))
        filtered = [r for r in records if outcome=='All' or r['outcome']==outcome]
        st.dataframe([{'Source row':r['row'],'Event ID':r['source_event_id'],'Result':OUTCOMES.get(r['outcome'],r['outcome'])} for r in filtered],hide_index=True,width='stretch')
        if filtered:
            record = st.selectbox('View record details',filtered,format_func=lambda r:f"Row {r['row']} · {r['source_event_id'] or 'Missing event ID'}")
            a,b = st.columns(2)
            a.write('**Original**')
            a.json(record['payload'])
            b.write('**Converted**')
            b.json(record['normalized'] or {'result':'Could not convert; see the correction instructions.'})
    # Certification/readiness assess current airline evidence, not just this run.
    # Older reports remain selectable, and stale evidence is clearly labeled.
    with st.expander('Integration checks & technical review status'):
        st.caption('These checks cover the airline’s full history and latest import, even when viewing an older file. This is proposed technical acceptance, not aviation safety certification.')
        st.write('**'+ready['status'].replace('_',' ')+'**')
        if ready['certification_stale']:
            st.warning('Setup or evidence changed since the last checks. Refresh them to assess the current state.')
        for action in ready['next_actions']:
            st.write('• '+action)
        if st.button('Refresh integration checks'):
            service.certify(cid)
            notify('Integration checks updated.')
        if data['certifications']:
            cert = st.selectbox('Check report',data['certifications'],format_func=lambda c:f"Report #{c['id']} · {c['created_at'][:16]}")
            st.dataframe(cert['checks'],hide_index=True,width='stretch')
        st.caption(ready['criteria'])
    with st.expander('Airline records & activity coverage'):
        st.caption('Accepted records across all imports for this airline.')
        if data['events']:
            frame = pd.DataFrame(data['events'])
            kinds = st.multiselect('Activity types',sorted(frame.event_type.unique()))
            if kinds:
                frame = frame[frame.event_type.isin(kinds)]
            st.dataframe(frame,hide_index=True,width='stretch')
            count = frame.groupby('event_type').size().reset_index(name='Events')
            st.plotly_chart(px.bar(count,x='event_type',y='Events',color_discrete_sequence=['#0D7C72']),width='stretch')
            st.download_button('Download displayed events as CSV',frame.to_csv(index=False),f'{cid}_events.csv','text/csv')
        else:
            st.info('Accepted events will appear after valid records are imported.')
    # Advanced YAML editing uses the same validation/version check as guided review.
    # Saving setup cannot reinterpret records already accepted under older versions.
    with st.expander('Advanced setup & version history'):
        st.caption('Future imports use the active version. Historical records keep their original setup. For guided edits, upload a file and use Review setup.')
        text = st.text_area('Active setup (YAML)',yaml.safe_dump(data['config'],sort_keys=False),height=300,key=f"yaml_{cid}_{data['version']}")
        if st.button('Validate and save setup'):
            try:
                service.save_configuration(text,cid,data['version'])
                notify('Setup saved. Import a file using this version and refresh integration checks.')
            except ValueError as exc:
                st.error(str(exc))
        version = st.selectbox('Inspect saved version',data['versions'],format_func=lambda v:f"Version {v['version']} · {v['created_at'][:16]}")
        st.code(yaml.safe_dump(version['config'],sort_keys=False),language='yaml')
        st.download_button('Download this setup version',yaml.safe_dump(version['config'],sort_keys=False),f"{cid}_v{version['version']}.yaml",'application/yaml')

# Show every airline side by side: where it stands, what blocks it and whether its files are
# improving. This is the view for deciding which airline needs attention next.
def portfolio(service):
    airlines = service.overview()
    st.title('Onboarding overview')
    st.write('Where each airline stands, what is blocking it, and whether its data is getting better.')
    ready = [a for a in airlines if a['status'] == 'READY FOR TECHNICAL REVIEW']
    for column, label, value in zip(st.columns(4), ['Airlines', 'Ready for review', 'Blocked', 'Records waiting'], [len(airlines), len(ready), sum(a['status'] == 'BLOCKED' for a in airlines), sum(a['pending_records'] for a in airlines)], strict=True):
        column.metric(label, value)
    percent = st.column_config.ProgressColumn
    def whole(share):
        return None if share is None else round(share, 2)

    st.dataframe(
        [{'Airline':a['name'], 'Status':a['status'].capitalize(), 'First file usable':whole(a['first_file_usable']), 'Latest file usable':whole(a['latest_file_usable']), 'Saved events':a['accepted_events'], 'Open errors':a['open_errors'], 'Time to ready':'Not yet' if a['minutes_to_ready'] is None else f"{a['minutes_to_ready']:g} min"} for a in airlines],
        hide_index=True, width='stretch',
        column_config={'First file usable':percent(format='percent', min_value=0, max_value=1, help='Share of rows in the first import that were saved or already saved.'), 'Latest file usable':percent(format='percent', min_value=0, max_value=1), 'Time to ready':st.column_config.TextColumn(help='From the first import until the acceptance checks first passed.')})
    chosen = st.selectbox('Airline details', airlines, format_func=lambda a:a['name'])
    left, right = st.columns(2)
    with left:
        st.subheader('What to do next')
        for action in chosen['next_actions']:
            st.write('• '+action)
        if not chosen['next_actions']:
            st.success('No automated blockers. An engineer can start the technical review.')
        for blocker in chosen['blockers']:
            st.caption('Blocked by: '+blocker)
        if st.button('Import a file for this airline', type='primary'):
            st.session_state.result_customer = chosen['customer_id']
            navigate('Upload')
    with right:
        st.subheader('Main causes of problems')
        quality = service.quality(chosen['customer_id'])
        if quality['causes']:
            st.dataframe([{'Cause':c['category'].replace('_',' ').capitalize(), 'Seen':c['occurrences'], 'Open':c['still_open'], 'Running share':whole(c['cumulative_share'])} for c in quality['causes']], hide_index=True, width='stretch', column_config={'Running share':percent(format='percent', min_value=0, max_value=1, help='Share of all problems covered by this cause and those above it.')})
        else:
            st.info('No problems recorded for this airline.')

# Configure the offline workspace, initialize shared resources, and render exactly one workflow
# step. Styling controls spacing and narrow-screen wrapping; session state persists business
# choices across Streamlit reruns.
def main():
    st.set_page_config(page_title='Ops Onboard',page_icon='✈',layout='wide',initial_sidebar_state='collapsed')
    st.markdown('''<style>
    .block-container{max-width:1080px;padding-top:4.5rem;padding-bottom:3rem}
    h1{font-size:2.1rem!important;letter-spacing:-.06rem}h2{font-size:1.3rem!important}h3{font-size:1.05rem!important}
    .brand{font-weight:750;letter-spacing:.12rem;color:#14594F;font-size:.85rem;margin-bottom:1.5rem}.brand span{font-weight:400;letter-spacing:0;color:#617580;margin-left:.75rem;padding-left:.75rem;border-left:1px solid #C9D5DA}
    .steps{display:flex;gap:12px;margin:1rem 0 2rem}.step{flex:1;padding:12px 16px;border-bottom:3px solid #DEE6E9;color:#617580;font-size:.9rem}.step.active{color:#096C60;border-color:#0D7C72;font-weight:700}
    [data-testid="stMetric"]{background:white;border:1px solid #E1E8EB;padding:15px;border-radius:10px}[data-testid="stMetricValue"]{font-size:1.65rem}.stAppDeployButton{display:none}
    .foot{margin-top:2rem;color:#778A94;font-size:.75rem;border-top:1px solid #DEE6E9;padding-top:1rem}
    @media(max-width:750px){.step{padding:10px 4px;font-size:.8rem}[data-testid="stHorizontalBlock"]{flex-wrap:wrap}[data-testid="stColumn"]{min-width:200px}}
    </style>''',unsafe_allow_html=True)
    service = platform()
    names = {c['id']:c['name'] for c in service.customers()}
    st.session_state.setdefault('step','Upload')
    st.session_state.setdefault('upload_generation',0)
    showing_overview = st.session_state.step == 'Overview'
    brand,switch = st.columns([3,1])
    brand.markdown('<div class="brand">OPS ONBOARD<span>Airport operations example</span></div>',unsafe_allow_html=True)
    if switch.button('Import a file' if showing_overview else 'Onboarding overview',width='stretch'):
        navigate('Upload' if showing_overview else 'Overview')
    if not showing_overview:
        st.markdown('<div class="steps">'+''.join(f'<div class="step {"active" if st.session_state.step==label else ""}">{i}. {label}</div>' for i,label in enumerate(['Upload','Review setup','Results'],1))+'</div>',unsafe_allow_html=True)
    if st.session_state.get('flash'):
        st.success(st.session_state.pop('flash'))
    if st.session_state.step == 'Review setup':
        review(service)
    elif st.session_state.step == 'Results':
        results(service,names)
    elif showing_overview:
        portfolio(service)
    else:
        upload(service,names)
    st.markdown('<div class="foot">All bundled airlines and records are fictional</div>',unsafe_allow_html=True)
