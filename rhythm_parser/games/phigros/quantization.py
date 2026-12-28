"""Phigros rhythm recognition: exact regions and bounded musical structures.

All input/output coordinates use the native 128-unit clock. This module is
used by formal analysis and the workbench source-value candidates.
"""
from dataclasses import dataclass
from fractions import Fraction as F
from functools import lru_cache
from heapq import merge
from itertools import accumulate
from math import log2


@dataclass(frozen=True)
class Grid:
    family: str
    unit: F
    cycle: F
    prior: float


GRIDS = [Grid('triplet',F(32,3*2**i),max(F(32),F(32,2**i)),1.5+.25*i) for i in range(4)]
GRIDS += [Grid(name,F(128,k*2**i),max(F(32),F(128,2**i)),3+.25*i)
          for name,k in [('quintuplet',5),('septuplet',7)] for i in range(4 if k==5 else 3)]
GRIDS += [Grid('swing-7:5-forward',F(0),cycle,1.75) for cycle in (F(32),F(16))]
GRIDS.append(Grid('swing-5:3-forward',F(0),F(16),1.5))
MAX_GROUP_NOTES = 96
SIMPLE_MULTIPLES = {1,2,3,4,6,8,12,16}
EXACT_DURATIONS = {F(2),F(4),F(6),F(8),F(12)}
# Only 32nds and rounded 24ths can bypass the regional search.
EXACT_MIXED_GRID = {0:F(0), 4:F(4), 5:F(16,3), 8:F(8), 11:F(32,3), 12:F(12)}
GRID_64 = Grid('binary-64',F(2),F(16),3.0)


def snap(time,grid,phase=None):
    if grid.family.startswith('swing-'):
        cycle=grid.cycle
        phase=swing_phase(grid) if phase is None else phase
        base=time//cycle*cycle
        return min((base+shift for shift in (-cycle+phase,0,phase,cycle,cycle+phase)),key=lambda v:(abs(time-v),v))
    return round(time/grid.unit)*grid.unit


def swing_phase(grid):
    if grid.family=='swing-5:3-forward':
        return F(10)
    if grid.family=='swing-7:5-forward':
        return grid.cycle*F(7,12)


def exact_mixed_position(time):
    time=F(time)
    if time.denominator!=1:
        return None
    cycle,phase=divmod(time.numerator,16)
    position=EXACT_MIXED_GRID.get(phase)
    return None if position is None else F(cycle*16)+position


NON_SWING_GRIDS = tuple(grid for grid in GRIDS if not grid.family.startswith('swing-'))
GRID_PRIMES = {'triplet':3,'quintuplet':5,'septuplet':7}
GRID_PARAMS = tuple(
    (grid, grid.family.startswith('swing-'),
     grid.cycle if grid.family.startswith('swing-') else grid.unit*GRID_PRIMES[grid.family],
     swing_phase(grid) if grid.family.startswith('swing-') else None)
    for grid in GRIDS
)


def allowed_multiple(family, multiple):
    """Count grid steps, including binary spans of 3 * 2**n triplet steps."""
    if family!='triplet':
        return multiple in SIMPLE_MULTIPLES
    if multiple.denominator!=1 or multiple<=0:
        return False
    count=multiple.numerator
    # Strip the power of two to recognize 1, 3 or 5 times any binary scale.
    return count//(count & -count) in (1,3,5)


@lru_cache(maxsize=8192)
def description(ticks):
    """A repeated rhythm needs one description, rather than one per note."""
    count=len(ticks)
    period=count
    for p in range(1,count//2+1):
        if all(ticks[i]==ticks[i%p] for i in range(p,count)):
            period=p
            break
    return .5*log2(period+1)+.3*(len(set(ticks))-1)


@lru_cache(maxsize=8192)
def ordinary_duration(ticks):
    return ticks.denominator==1 and (ticks%4==0 or ticks in (1,2,3,6))


@lru_cache(maxsize=8192)
def binary_duration(ticks):
    return ticks.denominator==1 and ticks>0 and (ticks.numerator & (ticks.numerator-1))==0


def odd_gap(ticks):
    return ticks.denominator!=1 or ticks.numerator%2!=0


@lru_cache(maxsize=8192)
def basic_duration(ticks):
    """An ordinary base note, including a single dot, in native units."""
    if ticks<=0 or ticks.denominator!=1:
        return False
    number=ticks.numerator
    while number%2==0:
        number//=2
    return number in (1,3)


def triplet_runs_valid(first,target,cycle,has_triplet):
    """Require triplet evidence and matching phase across whole grid cycles."""
    total=target-first
    return has_triplet and total>0 and total%cycle==0


def tuplet_structure_valid(ticks,grid):
    """Quintuplets/septuplets need direct equal-subdivision evidence.
    An integer total alone does not establish an arbitrary 2:4:1 or 4:3:3
    partition. Preserve the explicitly accepted coarse five-note swing.
    """
    prime={'quintuplet':5,'septuplet':7}[grid.family]
    runs=[]
    run=[]
    for tick in (*ticks,F(0)):
        if tick.denominator==prime:
            run.append(tick)
        elif run:
            runs.append(run)
            run=[]
    if not runs:
        return False
    for run in runs:
        if not basic_duration(sum(run,F(0))):
            return False
        longest=streak=0
        for tick in run:
            streak=streak+1 if tick==grid.unit else 0
            longest=max(longest,streak)
        if longest>=3:
            continue
        # 5 10. 10. is a supported coarse pattern. Do not infer its faster
        # 10 20. 20. counterpart solely because 4+3+3 closes a cycle.
        units=[tick/grid.unit for tick in run]
        coarse_swing=(prime==5 and grid.unit>=F(32,5) and len(units)%3==0
                      and all(tuple(units[i:i+3]) in ((4,3,3),(3,3,4),(3,4,3))
                              for i in range(0,len(units),3)))
        if not coarse_swing:
            return False
    return True


def binary_candidates(times,gaps,start,protected,strong_ordinary,force_search):
    """Keep exact binary spans. In regional search also fit supported 64ths."""
    first=times[start]
    snap_64=force_search and first%GRID_64.unit==0
    ticks=[]
    residual=0
    max_error=F(0)
    previous=first
    uses_64=False
    has_short_note=False
    for end in range(start+1,min(len(times),start+MAX_GROUP_NOTES+1)):
        raw=gaps[end-1]
        if snap_64:
            if raw<GRID_64.unit:
                break
            target=snap(times[end],GRID_64)
        elif odd_gap(raw):
            break
        else:
            target=times[end]
        gap=target-previous
        error=abs(target-times[end])
        gap_error=abs(gap-raw)
        if gap<=0 or gap_error>1 or (strong_ordinary[end-1] and gap_error):
            break
        if protected[end-1] and (error or previous!=times[end-1]):
            break
        ticks.append(gap)
        previous=target
        residual+=float(error**2+gap_error**2)/4
        max_error=max(max_error,error,gap_error)
        uses_64 |= gap%4!=0
        has_short_note |= raw==gap==GRID_64.unit
        # Don't round isolated 128ths just because every other tick is close.
        if max_error and (not has_short_note or error):
            continue
        fine=force_search and uses_64
        prior=GRID_64.prior if fine and not has_short_note else 0
        binary_ticks=tuple(ticks)
        yield (end,first,target,GRID_64.family if fine else 'ordinary',
               prior+description(binary_ticks)+residual,binary_ticks,max_error)


def candidates(times,gaps,start,odd_prefix,protected,strong_ordinary,anchors,
              valid_anchors,has_wildcard,swing_targets,force_search=False):
    source_anchor_allowed=has_wildcard or times[start] in valid_anchors
    if source_anchor_allowed:
        yield from binary_candidates(times,gaps,start,protected,strong_ordinary,force_search)

    rigid=[]
    shift_starts=None
    for end in range(start+1,min(len(times),start+MAX_GROUP_NOTES+1)):
        gap=gaps[end-1]
        if not ordinary_duration(gap) or (rigid and gap!=rigid[-1]):
            break
        rigid.append(gap)
        if len(rigid)<3:
            continue
        if shift_starts is None:
            shift_starts=[]
            seen_shift_starts=set()
            for grid in NON_SWING_GRIDS:
                for first in (snap(times[start],grid),*anchors):
                    if first not in seen_shift_starts:
                        seen_shift_starts.add(first)
                        if has_wildcard or first in valid_anchors:
                            shift_starts.append(first)
        phrase_length=times[end]-times[start]
        rigid_ticks=tuple(rigid)
        rigid_description=description(rigid_ticks)
        for first in shift_starts:
            shift=first-times[start]
            if not shift or abs(shift)>2:
                continue
            target=first+phrase_length
            if abs(target-times[end])>2:
                continue
            yield end,first,target,'ordinary-shift',(
                .75+rigid_description+float(shift**2+(target-times[end])**2)/4),rigid_ticks,max(abs(shift),abs(target-times[end]))

    raw_gap=gaps[start]
    anchor=F(round(times[start+1]/8)*8)
    adjusted=anchor-times[start]
    error=abs(anchor-times[start+1])
    if source_anchor_allowed and odd_gap(raw_gap) and raw_gap>=16 and adjusted>0 and error<=2 and adjusted%4==0:
        yield start+1,times[start],anchor,'boundary',1+float(error**2)/4,(adjusted,),error

    for grid,swing,cycle,swing_long in GRID_PARAMS:
        swing_53=grid.family.startswith('swing-5:3-')
        starts={snap(times[start],grid,swing_long)}
        starts.update(anchors)
        for first in starts:
            if abs(first-times[start])>2:
                continue
            if not has_wildcard and first not in valid_anchors:
                continue
            if swing and first%cycle!=0:
                continue
            ticks=[]
            target=first
            residual=float((first-times[start])**2)/4
            max_error=abs(first-times[start])
            genuine=False
            has_triplet=False
            special_count=0
            close_count=0
            sample_ranges={}
            range_valid=True
            for end in range(start+1,min(len(times),start+MAX_GROUP_NOTES+1)):
                if swing:
                    cache_key=(grid,end)
                    if cache_key not in swing_targets:
                        swing_targets[cache_key]=snap(times[end],grid,swing_long)
                    next_target=swing_targets[cache_key]
                else:
                    next_target=first+snap(times[end]-first,grid)
                gap=next_target-target
                onset_error=abs(next_target-times[end])
                raw_gap=gaps[end-1]
                gap_error=abs(gap-raw_gap)
                # 10+6 fits the native clock exactly. Do not steal 11+5
                # triplets or 9+7 approximations of 7:5.
                if swing:
                    short_part=(end-start)%2==0
                    if gap!=(cycle-swing_long if short_part else swing_long):
                        break
                    if short_part and gaps[end-2]<=raw_gap:
                        break
                if swing_53 and (onset_error or gap_error):
                    break
                if gap<=0 or max(onset_error,gap_error)>2:
                    break
                if strong_ordinary[end-1] and raw_gap in EXACT_DURATIONS and gap_error!=0:
                    break
                exact_ordinary=(gap.denominator==1 and gap_error==0 and onset_error==0 and target==times[end-1])
                if protected[end-1] and (target!=times[end-1] or next_target!=times[end]):
                    break
                if strong_ordinary[end-1] and gap!=raw_gap:
                    break
                if not swing:
                    multiple=gap/grid.unit
                    long_closing=(grid.family=='triplet' and gap>=32 and multiple.denominator==1
                                  and genuine and triplet_runs_valid(first,next_target,cycle,
                                                                     has_triplet or gap.denominator==3))
                    if not ordinary_duration(gap) and not allowed_multiple(grid.family,multiple) and not long_closing:
                        break
                ticks.append(gap)
                if not swing and gap.denominator!=1:
                    special_count+=1
                    if gap_error<=1:
                        close_count+=1
                    sample_min,sample_max=sample_ranges.get(gap,(raw_gap,raw_gap))
                    sample_min=min(sample_min,raw_gap)
                    sample_max=max(sample_max,raw_gap)
                    sample_ranges[gap]=(sample_min,sample_max)
                    if sample_max-sample_min>2:
                        range_valid=False
                residual+=float(onset_error**2+gap_error**2)/4
                max_error=max(max_error,onset_error,gap_error)
                target=next_target
                if not swing:
                    genuine |= gap.denominator in (3,5,7)
                    if grid.family=='triplet':
                        has_triplet |= gap.denominator==3
                        if not triplet_runs_valid(first,target,cycle,has_triplet):
                            continue
                    elif len(ticks)<3 or (target-first)%cycle or not basic_duration(target-first) or not genuine:
                        continue
                elif len(ticks)%2:
                    continue
                if not force_search and not swing and odd_prefix[end]==odd_prefix[start]:
                    continue
                if exact_ordinary and not swing_53:
                    continue
                if not swing and not (special_count>0 and close_count*3>=special_count*2 and range_valid):
                    continue
                if grid.family in ('quintuplet','septuplet') and not tuplet_structure_valid(ticks,grid):
                    continue
                candidate_ticks=tuple(ticks)
                score=grid.prior+description(candidate_ticks)+residual
                yield end,first,target,grid.family,score,candidate_ticks,max_error

    first=times[start]
    target=times[start+1]
    gap=target-first
    error=max(abs(first-times[start]),abs(target-times[start+1]),abs(gap-gaps[start]))
    if source_anchor_allowed and gap>0 and error<=2:
        family='source-exact' if gap.denominator!=1 else 'fallback'
        yield start+1,first,target,family,8+float(error**2),(gap,),error

def quantize_fallback(times,groups,grid):
    """Requantize unresolved spans only; keep recognized groups and anchors.
    Failed spans stay explicitly unresolved rather than silently violating
    source precision or snapping neighboring recognized notes.
    """
    if grid==128:
        return groups
    unit=F(4,3)
    result=[]
    index=0
    while index<len(groups):
        group=groups[index]
        if group['family']!='fallback':
            result.append(group)
            index+=1
            continue
        last=index+1
        while last<len(groups) and groups[last]['family']=='fallback':
            last+=1
        span=groups[index:last]
        start,end=span[0]['start'],span[-1]['end']
        left,right=span[0]['first'],span[-1]['last']
        targets=[left]+[round(times[i]/unit)*unit for i in range(start+1,end)]+[right]
        ticks=tuple(b-a for a,b in zip(targets,targets[1:]))
        original=[times[i+1]-times[i] for i in range(start,end)]
        onset_errors=[abs(t-times[i]) for i,t in zip(range(start,end+1),targets)]
        errors=[abs(a-b) for a,b in zip(ticks,original)]
        valid=(left%unit==0 and right%unit==0 and all(t>0 for t in ticks)
               and max(onset_errors+errors)<=2
               and all(a==b for a,b in zip(ticks,original) if a in EXACT_DURATIONS or b in EXACT_DURATIONS))
        if valid:
            result.append(dict(family='fallback96',start=start,end=end,first=left,last=right,ticks=ticks,
                               max_error=max(onset_errors+errors),local_score=sum(g['local_score'] for g in span),fallback_grid=96))
        else:
            result.extend(dict(g,family='fallback_unresolved',fallback_grid=96) for g in span)
        index=last
    return result


def _decode(times,fallback_grid=128,*,fixed_indices=(),force_search=False):
    times=list(map(F,times))
    if not times:
        return [],[]
    if any(b<=a for a,b in zip(times,times[1:])):
        raise ValueError('Onsets must increase')
    gaps=[b-a for a,b in zip(times,times[1:])]
    seeds=[i for i,gap in enumerate(gaps) if odd_gap(gap)]
    if not seeds and not force_search:
        from rhythm_parser.chart.rhythm import convert_dotted
        return [convert_dotted(str(F(128)/g)) for g in gaps]+['-'],[
            dict(family='ordinary',start=0,end=len(gaps),first=times[0],last=times[-1],
                 ticks=tuple(gaps),max_error=F(0),local_score=description(tuple(gaps)))]
    strong_ordinary=[False]*len(gaps)
    run_start=0
    while run_start<len(gaps):
        run_end=run_start+1
        while run_end<len(gaps) and gaps[run_end]==gaps[run_start]:
            run_end+=1
        if run_end-run_start>=3 and binary_duration(gaps[run_start]):
            for index in range(run_start,run_end):
                strong_ordinary[index]=True
        run_start=run_end
    # A fractional gap carries sub-unit source precision. Lock both of its
    # endpoints, including at neighboring groups, rather than merely limiting
    # the size of a change. Unrecognized exact fractions stay source-exact.
    locked={j for i,g in enumerate(gaps) if g.denominator!=1 for j in (i,i+1)}
    locked.update(fixed_indices)
    odd_prefix=list(accumulate((int(odd_gap(g)) for g in gaps),initial=0))
    if force_search:
        protected=[False]*len(gaps)
    else:
        protected=[]
        seed_index=0
        for index in range(len(gaps)):
            lower=times[index]-32
            upper=times[index+1]+32
            while seed_index<len(seeds) and times[seeds[seed_index]+1]<lower:
                seed_index+=1
            protected.append(seed_index==len(seeds) or times[seeds[seed_index]]>upper)
    states=[{} for _ in times]
    states[0][('start',None)]=(0,0,None)
    swing_targets={}
    for start in range(len(times)-1):
        if not states[start]:
            continue
        wildcard_states=[]
        states_by_anchor={}
        anchors=[]
        seen_anchors=set()
        for order,((previous,anchor),node) in enumerate(states[start].items()):
            entry=(order,previous,anchor,node)
            if anchor is None:
                wildcard_states.append(entry)
            else:
                states_by_anchor.setdefault(anchor,[]).append(entry)
                if abs(anchor-times[start])<=2 and anchor not in seen_anchors:
                    seen_anchors.add(anchor)
                    anchors.append(anchor)
        anchors=tuple(anchors)
        valid_anchors=set(anchors)
        has_wildcard=bool(wildcard_states)
        for end,first,target,family,score,ticks,error in candidates(
                times,gaps,start,odd_prefix,protected,strong_ordinary,anchors,
                valid_anchors,has_wildcard,swing_targets,force_search):
            if locked:
                positions=accumulate(ticks,initial=first)
                if any(position!=times[i] for i,position in enumerate(positions,start) if i in locked):
                    continue
            winner=None
            anchored_states=states_by_anchor.get(first,())
            if wildcard_states and anchored_states:
                compatible_states=merge(wildcard_states,anchored_states,key=lambda entry:entry[0])
            elif wildcard_states:
                compatible_states=wildcard_states
            else:
                compatible_states=anchored_states
            for _,previous,anchor,node in compatible_states:
                if previous=='boundary' and family in ('ordinary',GRID_64.family,'fallback','boundary'):
                    continue
                # Beat = 32 input units. Mid-beat family changes need more
                # evidence than a change on a complete quarter-note boundary.
                neutral_phrase=family=='ordinary-shift' or previous=='ordinary-shift'
                switch=0 if neutral_phrase or previous in ('start',family) else (1 if first%32==0 else 4)
                proposal=(node[0]+score+switch,node[1]+1)
                if winner is None or proposal<winner[0]:
                    winner=(proposal,node,previous,anchor)
            if winner is None:
                continue
            key=(family,target)
            old=states[end].get(key)
            if old is None or winner[0]<old[:2]:
                group=dict(family=family,start=start,end=end,first=first,last=target,
                           ticks=ticks,max_error=error,local_score=score)
                states[end][key]=(*winner[0],(winner[1],group))
    if not states[-1]:
        raise ValueError('No continuous path satisfying both error bounds')
    final=[n for (family,target),n in states[-1].items() if family!='boundary']
    if not final:
        raise ValueError('Unclosed quantized boundary')
    node=min(final,key=lambda n:n[:2])
    groups=[]
    while node[2] is not None:
        node,group=node[2]
        groups.append(group)
    groups.reverse()
    groups=quantize_fallback(times,groups,fallback_grid)
    from rhythm_parser.chart.rhythm import convert_dotted
    values=[convert_dotted(str(F(128)/tick)) for g in groups for tick in g['ticks']]+['-']
    return values,groups


def grace_indices(times,kinds=None):
    gaps=[b-a for a,b in zip(times,times[1:])]
    possible=[i+1 for i,g in enumerate(gaps[:-1]) if g==1 and gaps[i+1]>1]
    graces=set()
    for index in possible:
        if kinds is not None:
            if set(kinds[index-1])&{'tap','hold'} and 'flick' in kinds[index]:
                graces.add(index)
        elif len(possible)>=2 and gaps[index]+1 in (4,8,12,16,24,32):
            graces.add(index)
    return graces


def main_indices_without_graces(times,kinds=None):
    """Return the original indices used for fitting and their grace exclusions."""
    times=list(map(F,times))
    graces=grace_indices(times,kinds)
    return tuple(index for index in range(len(times)) if index not in graces), graces


def analyze(times,kinds=None,*,fallback_grid=128,fixed_indices=(),force_search=False):
    """Exclude exact tap-to-flick grace offsets from main-grid detection."""
    if fallback_grid not in (128,96):
        raise ValueError('fallback_grid must be 128 or 96')
    times=list(map(F,times))
    if len(times)<2:
        return (['-'],[]) if times else ([],[])
    if kinds is not None and len(kinds)!=len(times):
        raise ValueError('Note-kind metadata must match the onsets')
    graces=grace_indices(times,kinds)
    if not graces:
        return _decode(times,fallback_grid,fixed_indices=fixed_indices,force_search=force_search)
    main_indices=[i for i in range(len(times)) if i not in graces]
    main_positions={original:index for index,original in enumerate(main_indices)}
    main_fixed={main_positions[index] for index in fixed_indices if index in main_positions}
    values,groups=_decode([times[i] for i in main_indices],fallback_grid,
                          fixed_indices=main_fixed,force_search=force_search)
    from rhythm_parser.chart.rhythm import duration,convert_dotted
    expanded=[]
    for i,value in enumerate(values[:-1]):
        first,last=main_indices[i:i+2]
        total=duration(value)*32
        offsets=[times[j]-times[first] for j in range(first,last)]+[total]
        for j,(left,right) in enumerate(zip(offsets,offsets[1:]),first):
            tick=right-left
            if tick<=0 or (tick in EXACT_DURATIONS and tick!=times[j+1]-times[j]):
                raise ValueError('Grace expansion would violate an exact duration')
            expanded.append(('@' if j in graces else '')+convert_dotted(str(F(128)/tick)))
    expanded.append('-')
    for group in groups:
        group['start']=main_indices[group['start']]
        group['end']=main_indices[group['end']]
        group['ticks']=tuple(duration(v)*32 for v in expanded[group['start']:group['end']])
        group['graces']=sorted(j for j in graces if group['start']<=j<group['end'])
    return expanded,groups


def fit_native_region(times,kinds=None,*,fallback_grid=128):
    """Fit native onsets between actual half-beat anchors where needed."""
    times=list(map(F,times))
    if not times:
        return [],()
    if len(times)==1:
        exact=exact_mixed_position(times[0])
        return [times[0] if exact is None else exact],(False,)
    main_indices,graces=main_indices_without_graces(times,kinds)
    main_indices=list(main_indices)
    main_times=[times[index] for index in main_indices]
    grace_fixed=set()
    for index in range(len(main_indices)-1):
        if main_indices[index+1]>main_indices[index]+1:
            grace_fixed.update((index,index+1))
    anchors=[index for index,time in enumerate(main_times)
             if time.denominator==1 and time.numerator%16==0]
    anchor_set=set(anchors)
    boundaries=sorted({0,len(main_times)-1,*anchors})
    exact_positions=[exact_mixed_position(time) for time in main_times]
    fitted_main=[None]*len(main_times)
    for left,right in zip(boundaries,boundaries[1:]):
        source=main_times[left:right+1]
        exact=exact_positions[left:right+1]
        fixed_global={index for index in range(left,right+1)
                      if index in grace_fixed or index in anchor_set}
        fixed_indices={index-left for index in fixed_global}
        direct=[time if index in fixed_indices or position is None else position
                for index,(time,position) in enumerate(zip(source,exact))]
        complete=all(index in fixed_indices or time.denominator!=1 or position is not None
                     for index,(time,position) in enumerate(zip(source,exact)))
        if complete:
            region=direct
            if any(b<=a for a,b in zip(region,region[1:])):
                region=source
        else:
            values,groups=_decode(source,fallback_grid,fixed_indices=fixed_indices,
                                  force_search=True)
            from rhythm_parser.chart.rhythm import duration
            first=groups[0]['first'] if groups else source[0]
            region=[first]
            for value in values[:-1]:
                region.append(region[-1]+duration(value)*32)
            for index in fixed_indices:
                region[index]=source[index]
            if any(b<=a for a,b in zip(region,region[1:])):
                region=source
        for index,position in enumerate(region,left):
            fitted_main[index]=position
    fitted=[]
    main_cursor=0
    previous_main=None
    for index,time in enumerate(times):
        if index in graces:
            fitted.append(fitted_main[main_cursor-1]+time-times[previous_main])
        else:
            fitted.append(fitted_main[main_cursor])
            previous_main=index
            main_cursor+=1
    return fitted,tuple(index in graces for index in range(len(times)))


def configured_fallback(config):
    from rhythm_parser.config import read
    value = read(config.chart_dir).get(f'phi_fallback_{config.chart}', '128')
    if value not in ('128', '96'):
        raise ValueError('Phigros fallback must be 128 or 96')
    return int(value)
