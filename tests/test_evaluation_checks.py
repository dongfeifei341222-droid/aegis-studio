"""Geometry semantics checks must fail on a valid but wrong model."""
from scripts.evaluate_generation import local_url,measure_step,tokens,percentile
import pytest
import cadquery as cq


def test_valid_solid_is_not_enough(tmp_path):
    solid=cq.Workplane('XY').box(60,40,8,centered=(True,True,False))
    path=tmp_path/'missing-pocket.step'
    cq.exporters.export(solid,str(path))
    result=measure_step(path,{'bboxMm':{'x':60,'y':40,'z':8},'volumeMm3':18240,'materialProbes':[{'point':[0,0,6],'inside':False}]})
    assert not result['passed']
    assert result['checks'][0]['passed']
    assert any(not c['passed'] and 'probe' in c['name'] for c in result['checks'])


def test_correct_pocket_passes(tmp_path):
    solid=cq.Workplane('XY').box(60,40,8,centered=(True,True,False)).faces('>Z').workplane().rect(20,12).cutBlind(-4)
    path=tmp_path/'pocket.step'
    cq.exporters.export(solid,str(path))
    assert measure_step(path,{'volumeMm3':18240,'materialProbes':[{'point':[0,0,6],'inside':False},{'point':[0,0,2],'inside':True}]})['passed']


@pytest.mark.parametrize('url',['https://example.com','http://127.0.0.1:8000/other','http://user:pass@localhost:8000','file:///tmp/a'])
def test_eval_does_not_send_inputs_to_unrelated_endpoints(url):
    with pytest.raises(ValueError):
        local_url(url)


def test_token_totals_include_repair_but_missing_usage_is_explicit():
    assert tokens([{'inputTokens':100,'outputTokens':20},{'inputTokens':80,'outputTokens':10}]) == {'inputTokens':180,'outputTokens':30,'cachedInputTokens':0,'complete':True}
    assert not tokens([{'inputTokens':100,'outputTokens':20},{}])['complete']
    assert percentile([2,1,8,4],.95)==8
