import pytest

from ops_onboard.demo import encode, sample_rows
from ops_onboard.domain import CustomerConfig
from ops_onboard.workflow import prepare


# An unchanged approved setup should import and certify successfully without adding a redundant
# configuration version.
def test_reviewed_import_does_not_version_identical_config(platform):
    cfg,version=platform.config('alpha')
    result=platform.import_reviewed(cfg,version,encode(sample_rows('alpha',False),'json'),'source.json')
    assert result['accepted']==96 and result['certification_id']
    assert platform.config('alpha')[1]==version
    assert platform.readiness('alpha')['status']=='READY FOR TECHNICAL REVIEW'

# An unreadable file must roll back new customer registration along with the failed import; no
# half-created airline should remain.
def test_atomic_new_customer_rolls_back_bad_file(platform):
    cfg,_=platform.config('alpha')
    new=CustomerConfig.model_validate(cfg.model_dump(mode='json')|{'customer_id':'charlie','name':'Charlie'})
    with pytest.raises(ValueError):
        platform.import_reviewed(new,0,b'invalid json','broken.json')
    assert 'charlie' not in {c['id'] for c in platform.customers()}

# A draft based on an older setup version must fail before creating a run, preserving the newer
# approved configuration.
def test_stale_setup_is_rejected_without_import(platform):
    cfg,version=platform.config('alpha')
    import yaml
    platform.save_configuration(yaml.safe_dump(cfg.model_dump(mode='json')),'alpha',version)
    with pytest.raises(ValueError,match='changed'):
        platform.import_reviewed(cfg,version,encode(sample_rows('alpha',False),'json'),'stale.json')
    assert not platform.snapshot('alpha')['runs']

# Draft widget identity must change when either customer or file bytes change, even when the
# filename is reused. Approved saved mappings remain the starting point.
def test_draft_identity_tracks_bytes_and_customer(platform):
    cfg,_=platform.config('alpha')
    payload=encode(sample_rows('alpha',False),'json')
    draft=prepare(payload,'same.json','alpha',cfg)
    assert draft['mappings']==cfg.mappings
    assert draft['key']!=prepare(payload,'same.json','bravo')['key']
    assert draft['key']!=prepare(encode(sample_rows('alpha'),'json'),'same.json','alpha',cfg)['key']
