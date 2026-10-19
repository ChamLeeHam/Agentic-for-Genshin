"""Explicit source chronology, version applicability and recorded change reviews."""
import json,re,time

FIELDS=('source_published_at','source_updated_at','verified_at','game_version_from','game_version_to',
        'release_status','update_policy','dependencies')


def version(value):
    return tuple(map(int,value.split('.'))) if isinstance(value,str) and re.fullmatch(r'\d{1,2}\.\d{1,2}',value) else None


def source_metadata(source):
    """Only transport supplied dates; model-generated indexing cannot certify them."""
    result={}
    for field in ('source_published_at','source_updated_at'):
        stamp=source.get(field,0)
        result[field]=stamp if type(stamp)is int and 0<=stamp<=time.time() else 0
    return result


def matches_version(row,target):
    target=version(target)
    if not target:return False
    lower=version(row.get('game_version_from') or row.get('applicable_version'))
    upper=version(row.get('game_version_to') or row.get('applicable_version'))
    # Unknown and open-ended ranges never assert support for future versions.
    return bool(lower and upper and lower<=target<=upper)


def review_reason(row,metadata,target,now,max_age_days,*,historical=False):
    if row.get('release_status','unknown') in ('unreleased','speculative'):return 'not_released'
    if target and not matches_version(row,target):return 'version_unknown_or_mismatch'
    verified=row.get('verified_at',0)
    if type(verified)is not int or verified<0 or verified>now:return 'invalid_verification'
    policy=row.get('update_policy','version_environment')
    days=min(max_age_days,180 if policy=='stable_mechanics' else 42)
    # Unknown verification remains unknown; an old article re-fetch cannot renew
    # a known source/verification age. Fetch age is still a transport cache bound.
    stamp=verified or row.get('source_updated_at') or row.get('source_published_at') or row.get('fetched_at',0)
    if stamp>now or (not historical and not 0<=now-stamp<=days*86400):return 'review_expired'
    try:dependencies=json.loads(row.get('dependencies','[]'))
    except (TypeError,ValueError):dependencies=[]
    names={row.get('topic'),*dependencies}
    for event in metadata.get('version_events',[]):
        if not names.intersection(event['entities']):continue
        if event['kind']!='mechanics_changed' and policy=='stable_mechanics':continue
        if target and version(target)<version(event['game_version']):continue
        if verified<=event['recorded_at']:return 'change_requires_review'
    return ''


def source_rank(row):
    # Fetching the same old page again must not improve its ranking.
    return (-row.get('verified_at',0),-row.get('source_updated_at',0),-row.get('source_published_at',0),
            -(row.get('score') or 0),row.get('url',''))


def evidence_metadata(row):
    result={field:row.get(field) or (0 if field.endswith('_at') else '[]' if field=='dependencies' else 'unknown') for field in FIELDS}
    result['update_policy']=row.get('update_policy') or 'version_environment'
    return result
