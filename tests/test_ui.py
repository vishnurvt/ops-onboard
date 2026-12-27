"""Real Streamlit script-runner tests for the guided workflow."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from ops_onboard.demo import encode
from ops_onboard.workflow import customer_slug, prepare


# Run the actual Streamlit script with a temporary database. Clear its resource cache between
# tests so one test cannot reuse another test's service factory.
@pytest.fixture
def workspace(database_url,monkeypatch):
    monkeypatch.setenv('OPS_ONBOARD_DB_URL',database_url)
    import streamlit as st
    st.cache_resource.clear()
    yield AppTest.from_file(str(Path(__file__).resolve().parent.parent/'app.py'),default_timeout=40)
    st.cache_resource.clear()

# Find a UI action by its user-visible label so tests exercise the intended control instead of
# depending on its position.
def button(app,label):
    return next(b for b in app.button if b.label==label)

# Find a selector by label so tests remain tied to the workflow contract rather than layout
# order.
def select(app,label):
    return next(s for s in app.selectbox if s.label==label)

# Drive the real example selection and review navigation. This helper establishes an approved-
# adapter preview through user-facing controls.
def sample_review(app,cid='alpha',filename='alpha_clean.json'):
    app.run()
    select(app,'Airline').set_value(cid).run()
    select(app,'Example file').set_value(filename).run()
    button(app,'Use this example').click().run()
    button(app,'Continue to review').click().run()
    assert not app.exception
    return app

# Exercise acknowledgment and the real save/import action, then require the rendered script to
# finish without exceptions.
def approve(app):
    next(c for c in app.checkbox if c.label.startswith('Mappings, activity meanings')).check().run()
    button(app,'Save setup and import').click().run()
    assert not app.exception

# The starting screen must expose upload immediately and keep Continue disabled until a source
# exists. Navigation should not require selecting a technical subsystem.
def test_upload_is_first_action_and_no_sidebar_menu(workspace):
    app=workspace.run()
    assert not app.exception
    assert app.title[0].value=='Airline data integration'
    assert len(app.get('file_uploader'))==1
    assert not app.sidebar.radio
    assert button(app,'Continue to review').disabled

# Drive both existing airline examples through review and approval. Verify duplicate results,
# working check refresh and customer selection when starting another import.
@pytest.mark.parametrize('cid,filename',[('alpha','alpha_clean.json'),('bravo','bravo_clean.csv')])
def test_existing_airline_replay_and_results(workspace,cid,filename):
    app=sample_review(workspace,cid,filename)
    assert button(app,'Save setup and import').disabled
    approve(app)
    assert app.title[0].value=='Import results'
    assert next(m for m in app.metric if m.label=='Already imported').value=='96'
    button(app,'Refresh integration checks').click().run()
    assert not app.exception
    button(app,'Import another file').click().run()
    assert select(app,'Airline').value==cid

# Create an airline through ordinary controls and canonical source fields. AppTest cannot drive
# the file input, so stage bytes through the real preparation function; the remaining
# registration/import path executes normally.
def test_new_airline_from_uploaded_source_without_yaml(workspace):
    app=workspace.run()
    next(r for r in app.radio if r.label=='Who is this file for?').set_value('Add an airline').run()
    next(t for t in app.text_input if t.label=='Airline name').set_value('Cedar Air').run()
    # AppTest cannot upload bytes; use the same preparation path as the file uploader.
    rows=[{'event_id':'CEDAR-1','event_type':'flight_arrival','occurred_at':'2026-10-20T14:00:00Z','status':'arrived','flight_id':'CD100','gate':'A1'}]
    draft=prepare(encode(rows,'json'),'cedar.json',customer_slug('Cedar Air'))
    draft.update(name='Cedar Air',version=0,config=None)
    app.session_state['draft']=draft
    app.run()
    button(app,'Continue to review').click().run()
    approve(app)
    assert next(m for m in app.metric if m.label=='Imported').value=='1'
    button(app,'Import another file').click().run()
    assert select(app,'Airline').value==customer_slug('Cedar Air')

# Changing the gate source must update the preview, survive back navigation and affect accepted
# normalization when approved.
def test_mapping_change_preview_and_back_preserve_draft(workspace):
    app=sample_review(workspace,'alpha','alpha_mapping_v1.json')
    select(app,'Gate').set_value('alternateGate').run()
    assert any('C21' in element.value for element in app.json)
    button(app,'Back to upload').click().run()
    button(app,'Continue to review').click().run()
    assert select(app,'Gate').value=='alternateGate'
    approve(app)
    assert next(m for m in app.metric if m.label=='Imported').value=='1'

# Verify that actual malformed/conflicting rows are reported by the UI and the recovery action
# reports remaining missing dependencies rather than inventing success.
def test_dirty_results_and_retry_controls(workspace):
    app=sample_review(workspace,'alpha','alpha_operations.json')
    approve(app)
    assert next(m for m in app.metric if m.label=='Needs correction').value=='4'
    assert next(m for m in app.metric if m.label=='Conflicting versions').value=='1'
    button(app,'Retry waiting records').click().run()
    assert not app.exception
    assert any('still need related information' in s.value for s in app.success)

# Historical imports must remain inspectable, with working validated setup editing available in
# the contextual advanced section.
def test_old_import_and_advanced_tools_accessible(workspace):
    app=workspace.run()
    button(app,'View these results').click().run()
    assert not app.exception
    assert any(e.label=='Advanced setup & version history' for e in app.expander)
    button(app,'Validate and save setup').click().run()
    assert not app.exception
    assert any('Setup saved' in s.value for s in app.success)

# The overview must report the seeded airlines' real state and hand over to the import flow with
# the chosen airline already selected.
def test_overview_shows_blockers_and_leads_to_import(workspace):
    app=workspace.run()
    button(app,'Onboarding overview').click().run()
    assert not app.exception
    assert app.title[0].value=='Onboarding overview'
    assert {m.label:m.value for m in app.metric}=={'Airlines':'2','Ready for review':'0','Blocked':'2','Records waiting':'2'}
    select(app,'Airline details').select_index(1).run()
    assert not app.exception
    button(app,'Import a file for this airline').click().run()
    assert app.title[0].value=='Airline data integration'
    assert select(app,'Airline').value=='bravo'
