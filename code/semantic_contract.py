"""One typed response contract for prompts and local preflight. No coercion of semantic labels."""
from typing import Literal, Annotated, Union
from datetime import date
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator, StringConstraints

Text=Annotated[str,StringConstraints(strip_whitespace=False,min_length=1,pattern=r'\S')]
Day=Annotated[str,StringConstraints(pattern=r'^\d{4}-\d{2}-\d{2}$')]
Scope=Literal['AI','DIGITAL']
Kind=Literal['COMMITMENT','DEPLOYMENT','CAPABILITY','ADOPTION','OPERATIONAL_VALUE','FINANCIAL_VALUE','ADVERSE_EVENT']
Modality=Literal['OBSERVED','PROSPECTIVE']
LinkKind=Literal['DEPLOYMENT_PROGRESS','FEATURE_PROGRESS','OBSERVED_USAGE','REPORTED_METRIC_SERIES','REPORTED_BENEFIT','ADVERSE_PROGRESS']
TimeBasis=Literal['EVENT_INTERVAL','REPORTED_SEQUENCE','PRIOR_DISCLOSURE','OBSERVATION_INTERVAL','EVENT_TO_MEASUREMENT']
class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
class Evidence(Strict):
    ref:Text
    quote:Text
class Existing(Strict):
    existing_id:Text
class Feature(Strict):
    name:Text
    reason:Text
    evidence:list[Evidence]=Field(min_length=1)
class Initiative(Feature):
    scope:Scope
class Detail(Strict):
    kind:Kind
    modality:Modality
    statement:Text
    event_start:Day|None=None
    event_end:Day|None=None
    measurement_start:Day|None=None
    measurement_end:Day|None=None
    observation_start:Day|None=None
    observation_end:Day|None=None
    measurement_basis:Literal['CUMULATIVE','PERIOD','POINT_IN_TIME']|None=None
    measurement_origin:Text|None=None
    measurement_grain:Literal['DAY','WEEK','MONTH','QUARTER','YEAR','OTHER']|None=None
    population:Text|None=None
    metric:Text|None=None
    metric_definition:Text|None=None
    unit:Text|None=None
    value:Text|None=None
    classification_correction:Text|None=None
    @model_validator(mode='after')
    def check(self):
        for prefix in ('event','observation'):
            a,b=getattr(self,prefix+'_start'),getattr(self,prefix+'_end')
            if (a is None)!=(b is None): raise ValueError(prefix+' requires two bounds or neither')
            if a and date.fromisoformat(a)>date.fromisoformat(b): raise ValueError(prefix+' reversed')
        if self.measurement_basis and not self.metric: raise ValueError('measurement basis requires metric')
        if self.measurement_origin and self.measurement_basis!='CUMULATIVE': raise ValueError('origin is for cumulative measurement')
        if self.measurement_grain and self.measurement_basis!='PERIOD': raise ValueError('grain is for period measurement')
        a,b=self.measurement_start,self.measurement_end
        for v in (a,b):
            if v: date.fromisoformat(v)
        if a and b and a>b: raise ValueError('measurement period reversed')
        if self.measurement_end and self.observation_end and self.measurement_end>self.observation_end: raise ValueError('measurement after observation cutoff')
        if self.value is not None and not self.metric: raise ValueError('value requires metric')
        if self.kind=='COMMITMENT' and self.modality!='PROSPECTIVE': raise ValueError('commitment is prospective')
        return self
class Decision(Strict):
    reason:Text
    evidence:list[Evidence]=Field(min_length=1)
class New(Decision):
    action:Literal['NEW_DETAIL']
    initiative:Existing|Initiative
    feature:Existing|Feature|None
    detail:Detail
class Same(Decision):
    action:Literal['SAME_EVENT']
    existing_detail_id:Text
    classification_correction:Text|None=None
class Exclude(Decision):
    action:Literal['DEFER','OUT_OF_SCOPE']
class Part(New):
    claim:list[Evidence]=Field(min_length=1)
class FactNew(New): fact_id:Text
class FactSame(Same): fact_id:Text
class FactExclude(Exclude): fact_id:Text
class Split(Strict):
    fact_id:Text
    action:Literal['SPLIT']
    reason:Text
    parts:list[Part]=Field(min_length=2,max_length=8)
Fact=Annotated[Union[FactNew,FactSame,FactExclude,Split],Field(discriminator='action')]
Single=Annotated[Union[New,Same,Exclude],Field(discriminator='action')]
class Batch(Strict):
    request_id:Text
    decisions:list[Fact]=Field(min_length=1,max_length=12)
class Pair(Decision):
    earlier_id:Text
    later_id:Text
class Link(Pair):
    action:Literal['LINK']
    kind:LinkKind
    time_basis:TimeBasis
class Reject(Pair):
    action:Literal['REJECT','DEFER']
PairDecision=Annotated[Union[Link,Reject],Field(discriminator='action')]
class Followups(Strict):
    request_id:Text
    decisions:list[PairDecision]

# Keep the legacy adapters/schema byte-compatible with existing paid receipts.
PRODUCT_FOLLOWUP_V2='semantic-resolution-2-followup-product2'
class RelativeProgress(Strict):
    earlier_scope:Evidence
    later_scope:Evidence
    sequence:Evidence
    scope_reason:Text
    sequence_reason:Text
class ProductLink(Link):
    time_basis:Literal['EVENT_INTERVAL','REPORTED_SEQUENCE','PRIOR_DISCLOSURE','OBSERVATION_INTERVAL','EVENT_TO_MEASUREMENT','DISCLOSED_PROGRESS']
    relative_progress:RelativeProgress|None=None
    @model_validator(mode='after')
    def check_relative(self):
        if (self.time_basis=='DISCLOSED_PROGRESS')!=(self.relative_progress is not None):
            raise ValueError('Explicit relative progress support required only for DISCLOSED_PROGRESS')
        if self.relative_progress and self.kind not in {'OBSERVED_USAGE','REPORTED_BENEFIT','ADVERSE_PROGRESS'}:
            raise ValueError('Relative progress is qualitative observed status only')
        return self
ProductPairDecision=Annotated[Union[ProductLink,Reject],Field(discriminator='action')]
class ProductFollowups(Strict):
    request_id:Text
    decisions:list[ProductPairDecision]

def pair_adapter(version=None):
    return TypeAdapter(ProductPairDecision if version==PRODUCT_FOLLOWUP_V2 else PairDecision)

def adapter_for(stage,version=None):
    return TypeAdapter(ProductFollowups) if stage=='FOLLOWUP' and version==PRODUCT_FOLLOWUP_V2 else ADAPTERS[stage]
ADAPTERS={'RESOLVE':TypeAdapter(Single),'RESOLVE_BATCH':TypeAdapter(Batch),'FOLLOWUP':TypeAdapter(Followups)}
FACT=TypeAdapter(Fact)
RULES='''Use the exact response JSON Schema, including uppercase enum codes, no additional fields, and JSON null for unknown optional fields. Scope is AI or DIGITAL, not a description. Dates are YYYY-MM-DD only: event_start/end bound uncertainty in when a specific event occurred; a known year/quarter may be bounded by its first/last day, never assert an exact date. measurement_start/end describe actual metric coverage (one or both can be unknown); observation_start/end bound the actual as-of/cutoff date, NOT the document year or publication date. Do not substitute publication date or fiscal year for a cutoff. For cumulative metrics state measurement_origin (e.g. since launch, if explicit); for period metrics state measurement_grain and actual period bounds where supported. Use CUMULATIVE, not an event interval from launch to reporting year. Population is people/entities measured, not the metric name. Metric definition includes numerator, denominator or counted phenomenon, scope and comparison basis where known; use consistent registry terminology only when the source supports equivalence. Keep quantities and qualifiers as strings. For follow-ups, OBSERVATION_INTERVAL requires source-supported ordered cutoff bounds, not publication order. EVENT_TO_MEASUREMENT links a dated earlier event to a later actual measured period or observation, not to a document date. For series require same measurement basis, metric definition, unit and population, same cumulative origin or comparable nonoverlapping periods; unknown is not a match. Reject or defer uncertain attribution. For shared R references, type=anchor requires the entire exact quote; type=block permits an exact unique substring. SPLIT claim is the exception: unique substring of original anchor. Do not invent evidence.'''
def schema(stage, *, version=None):
    s=adapter_for(stage,version).json_schema()
    if stage=='RESOLVE':
        # Single response has request_id at root in addition to action-specific fields.
        for v in s.get('$defs',{}).values():
            if 'action' in v.get('properties',{}):
                v['properties']['request_id']={'type':'string'};v['required'].append('request_id')
    return s

def validate(stage,response, *, version=None):
    if stage=='RESOLVE':
        if not isinstance(response,dict) or not isinstance(response.get('request_id'),str): raise ValueError('Missing request_id')
        ADAPTERS[stage].validate_python({k:v for k,v in response.items() if k!='request_id'})
    else: adapter_for(stage,version).validate_python(response)


def provider_format(stage, *, bounded_arrays=False, version=None):
    """Responses API strict object schema. Local validation retains all constraints.

    Convert Pydantic tagged unions to nested anyOf, and require all fields
    (optional Detail/Same fields already have explicit nullable types).
    Keep type, enum and object constraints; unsupported subset constraints
    such as regex and length remain enforced by the original local adapter.
    """
    if stage not in {'RESOLVE_BATCH','FOLLOWUP'}:
        raise ValueError('Unsupported structured pilot stage')
    def visit(node):
        if isinstance(node,list): return [visit(v) for v in node]
        if not isinstance(node,dict): return node
        result={}
        for key,val in node.items():
            if key in {'default','title','discriminator','pattern','minLength','maxLength'}:continue
            if key in {'minItems','maxItems'} and not bounded_arrays:continue
            if key in {'properties','$defs'}:
                result[key]={name:visit(spec) for name,spec in val.items()}
            elif key=='oneOf':result['anyOf']=visit(val)
            elif key=='const':result['enum']=[val]
            else:result[key]=visit(val)
        if result.get('type')=='object':
            result['additionalProperties']=False
            result['required']=list(result.get('properties',{}))
        return result
    return {'type':'json_schema','name':'bankai_'+stage.lower()+('_product2' if stage=='FOLLOWUP' and version==PRODUCT_FOLLOWUP_V2 else ''),'strict':True,'schema':visit(schema(stage,version=version))}
