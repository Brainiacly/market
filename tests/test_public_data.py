# /tests/test_public_data.py
from marketmirror.public_data import inventory, SERIES, training_use
from marketmirror.sql import read


class Repo:
    def rows(self, stmt, params):
        if 'version' in params:
            return [{'month':'2024-01'}, {'month':'2024-02'}]
        if params['key']=='rate15':
            return []
        if params['key']=='cpi':
            return [dict(month=m,value=100) for m in ['2020-01','2020-03','2022-01']]
        return [dict(month=f'2020-{i:02}',value=1) for i in range(1,13)]


def test_inventory_empty_model_and_years():
    page=inventory(Repo(), [])
    assert all(name in page for _,name,*_ in SERIES)
    assert 'No stored observations' in page and 'No approved forecast months' in page
    assert '12/12 · Complete' in page and '0/12 · No stored data' in page
    assert 'February 2020' in page and 'December 2021' in page
    assert 'LSTM or statistical reconstruction methods' in page and 'Unsupported gaps restrict comparisons' in page and 'no estimated observations are used' in page
    assert 'No model available' in page


def test_inventory_model_coverage_and_escaping():
    models=[dict(id='<active>',state='approved',metadata_json=dict(features=['home','rent'],first_month='2020-01',last_month='2023-12',train_through='2022-01',validation_through='2023-01',trained_at='2023')),
            dict(id='candidate',state='candidate',metadata_json=dict(features=['rate15'],trained_at='2024'))]
    page=inventory(Repo(),models)
    assert '&lt;active&gt;' in page and 'candidate' in page
    assert 'Active model: Used · Latest dated training: Not used' in page
    assert 'Active model: Not used · Latest dated training: Used' in page
    assert 'No approved forecast months published' in page
    assert 'January 2022' in page and 'Not recorded' in page
    assert training_use(dict(metadata_json={}), 'home')=='Inputs not recorded'


def test_legacy_models_do_not_claim_dates():
    page=inventory(Repo(),[dict(id='old',state='candidate',metadata_json={})])
    assert 'All saved training runs (1)' in page
    assert 'Latest dated training run</h3><p>No model available' in page
    assert 'Inputs not recorded' not in page  # No active or dated model to label


def test_readable_display_dates():
    from marketmirror.display_dates import display_dates
    assert display_dates('1975-10 to 2026-09') == 'October 1975 to September 2026'
    assert display_dates('2026-12-04T05:52:37Z') == 'December 4, 2026 at 5:52:37 AM UTC'
    assert display_dates('2026-12-04 20:48:21') == 'December 4, 2026 at 8:48:21 PM'
    assert display_dates('2026-12-04T12:00+00:00') == 'December 4, 2026 at 12:00 PM +00:00'
    assert display_dates('2026-12-04') == 'December 4, 2026'
    assert display_dates(None) == 'Not recorded'
    assert display_dates('No data / abc-2020-01 / 2020-13') == 'No data / abc-2020-01 / 2020-13'
