#include "acoustic.h"
#include <string.h>
#ifdef __AVR__
#include <avr/pgmspace.h>
#define ACOUSTIC_FLASH PROGMEM
#else
#define ACOUSTIC_FLASH
#endif

static uint16_t root32(uint32_t x) {
    uint32_t r=0, b=1UL<<30;
    while(b>x) b>>=2;
    while(b){ if(x>=r+b){x-=r+b;r=(r>>1)+b;}else r>>=1; b>>=2; }
    return (uint16_t)r;
}
static uint8_t level(uint16_t x){ return x>=510 ? 255 : (uint8_t)((x+1)/2); }
static uint16_t cap(uint32_t x,uint16_t max){return x>max?max:(uint16_t)x;}
static uint16_t diff(uint16_t a,uint16_t b){return a>b?a-b:b-a;}
static void put(uint8_t* p,uint8_t pos,uint8_t bits,uint32_t v){
    for(uint8_t i=0;i<bits;++i) if((v>>(bits-1-i))&1UL) p[(pos+i)/8]|=(uint8_t)(0x80U>>((pos+i)%8));
}
static void shares(const uint32_t* e,uint8_t& low,uint8_t& mid){
    // Per-block energies are bounded; window sums are scaled before multiplying.
    uint32_t a=e[0], b=e[1], c=e[2];
    while(a>20000000UL || b>20000000UL || c>20000000UL){a>>=1;b>>=1;c>>=1;}
    uint32_t s=a+b+c;
    low=s?(uint8_t)((a*63UL+s/2)/s):0;
    mid=s?(uint8_t)((b*63UL+s/2)/s):0;
    if((uint16_t)low+mid>63) mid=63-low;
}
// Sparse Goertzel bank: codes are actual DFT bin numbers, not interpolated frequencies.
static uint8_t dominant(const uint16_t* data,uint16_t n){
    static const uint8_t bins[] ACOUSTIC_FLASH={2,4,7,11,16,23,32,43,54,62};
    static const int16_t coeff[] ACOUSTIC_FLASH={2038,2009,1928,1757,1448,876,0,-1053,-1806,-2038};
    if(n<32) return 0;
    uint32_t sum=0; for(uint16_t i=0;i<n;++i)sum+=data[i];
    int16_t mean=(int16_t)(sum/n);
    uint32_t best=0; uint8_t code=0;
    for(uint8_t k=0;k<sizeof(bins);++k){
        int32_t a=0,b=0;
#ifdef __AVR__
        int16_t c=(int16_t)pgm_read_word(&coeff[k]);
#else
        int16_t c=coeff[k];
#endif
        for(uint16_t i=0;i<n;++i){
            int32_t x=((int16_t)data[i]-mean)/4;
            int32_t y=x+(a*c)/1024-b; b=a; a=y;
        }
        a/=16;b/=16;
        int32_t power=a*a+b*b-((a*c)/1024)*b;
        if(power>0 && (uint32_t)power>best){best=(uint32_t)power;
#ifdef __AVR__
            code=pgm_read_byte(&bins[k]);
#else
            code=bins[k];
#endif
        }
    }
    return code;
}
void acoustic_init(AcousticState* state){
    memset(state,0,sizeof(*state));
}
bool acoustic_begin(AcousticState* state, uint32_t interval_ms,uint32_t start_ms){
    if(interval_ms==0 || interval_ms>180000UL || (interval_ms+255)/256>ACOUSTIC_MAX_POINTS) return false;
    state->interval=interval_ms;state->start=start_ms%3600000UL; state->samples_seen=0;
    state->points=state->blocks=state->pulse_count=0; state->start_level=state->last_level; state->first_peak=state->last_peak=state->last_period=0;
    state->sum_period=state->sum_jitter=state->sum_level=state->sum_duration=0;
    memset(state->band_sum,0,sizeof(state->band_sum)); memset(state->best,0,sizeof(state->best));
    memset(&state->current,0,sizeof(state->current)); state->clipping=state->active=state->pulse_rejected=false;
    state->pulse_raw_peak=0;
    return true;
}
// Use the latest 16 block levels even across observation boundaries.
static void add_point(AcousticState* state){
    if(!state->group_count)return;
    uint8_t sorted[16];
    for(uint8_t i=0;i<state->group_count;++i){
        uint8_t x=state->group[i],j=i;
        while(j && sorted[j-1]>x){sorted[j]=sorted[j-1];--j;}
        sorted[j]=x;
    }
    uint8_t m=state->group_count/2;
    uint8_t v=state->group_count&1?sorted[m]:(uint8_t)(((uint16_t)sorted[m-1]+sorted[m]+1)/2);
    // Smooth only the slow envelope. Raw front detection is independent.
    // Use actual elapsed time: the final observation group may be shorter than 256 ms.
    uint32_t now_ms=state->samples_seen/8UL;
    uint32_t dt=now_ms-(uint32_t)state->points*256UL;
    if(!state->boundary_ready){
        state->smooth_q8=(uint16_t)v*256U;
        state->start_level=v;
        state->boundary_ready=true;
    }else{
        int32_t delta=(int32_t)v*256-(int32_t)state->smooth_q8;
        int32_t change=(delta*(int32_t)dt)/(int32_t)(ACOUSTIC_SLOW_TAU_MS+dt);
        state->smooth_q8=(uint16_t)((int32_t)state->smooth_q8+change);
    }
    v=(uint8_t)(((uint32_t)state->smooth_q8+128UL)/256UL);
    if(state->points<ACOUSTIC_MAX_POINTS)state->envelope[state->points++]=v;
    state->last_level=v;
}
static uint8_t envelope_value(const AcousticState* state,uint16_t i){
    return i?state->envelope[i-1]:state->start_level;
}
static uint32_t envelope_time(const AcousticState* state,uint16_t i){
    uint32_t t=(uint32_t)i*256UL;
    return t>state->interval?state->interval:t;
}
static void add_pulse(AcousticState* state, uint16_t end){
    state->current.duration=end-state->pulse_start;
    state->current.attack=state->current.time-state->pulse_start;
    state->current.decay=end>state->current.time?end-state->current.time:0;
    if(!state->current.duration)state->current.duration=1;
    if(!state->pulse_count)state->first_peak=state->current.time;
    else {
        uint16_t period=state->current.time-state->last_peak;
        state->sum_period+=period;
        if(state->pulse_count>1)state->sum_jitter+=diff(period,state->last_period);
        state->last_period=period;
    }
    state->last_peak=state->current.time;++state->pulse_count;
    state->sum_level+=level(state->current.rms);state->sum_duration+=state->current.duration;
    if(state->current.rms>state->best[0].rms){state->best[1]=state->best[0];state->best[0]=state->current;}
    else if(state->current.rms>state->best[1].rms)state->best[1]=state->current;
    state->active=false;
}
// Insertion sort is sufficient for the small fixed-size integer windows.
static uint16_t median(uint16_t* values,uint8_t count){
    if(!count)return 0;
    for(uint8_t i=1;i<count;++i){
        uint16_t x=values[i];uint8_t j=i;
        while(j && values[j-1]>x){values[j]=values[j-1];--j;}
        values[j]=x;
    }
    const uint8_t mid=count/2U;
    return count&1U?values[mid]:(uint16_t)(((uint32_t)values[mid-1]+values[mid])/2U);
}
static uint16_t recent_floor(const AcousticState* state){
    if(state->rms_history_count<3U)return state->previous_rms;
    uint16_t values[PULSE_FLOOR_BLOCKS];
    memcpy(values,state->rms_history,state->rms_history_count*sizeof(uint16_t));
    return median(values,state->rms_history_count);
}
// Search on individual DC-removed samples, independently of block RMS.
// A qualifying rising run may continue across a block boundary.
static uint16_t raw_front(AcousticState* state,int16_t sample){
    const uint16_t v=sample<0?(uint16_t)(-(int32_t)sample):(uint16_t)sample;
    uint16_t* h=state->raw_history;
    if(state->raw_history_count && v<h[2])state->raw_front_qualified=false;
    if(state->raw_history_count>=3U && h[0]<=h[1] && h[1]<=h[2] && h[2]<=v &&
       (uint16_t)(v-h[0])>=PULSE_RAW_MIN_RISE){
        state->raw_front_qualified=true;
    }
    h[0]=h[1];h[1]=h[2];h[2]=v;
    if(state->raw_history_count<3U)++state->raw_history_count;
    return state->raw_front_qualified?v:0U;
}
static uint32_t raw_threshold(uint16_t floor){
    const uint32_t t=((uint32_t)floor*PULSE_FLOOR_FACTOR_PERCENT+50U)/100U+PULSE_FLOOR_MARGIN;
    return t<PULSE_MIN_THRESHOLD?PULSE_MIN_THRESHOLD:t;
}
// Second floor: median excess of preceding local maxima of block raw peaks.
static uint16_t recent_peak_floor(const AcousticState* state){
    if(state->peak_history_count<PULSE_PEAK_MIN_HISTORY)return 0;
    uint16_t values[PULSE_PEAK_HISTORY];
    memcpy(values,state->peak_history,state->peak_history_count*sizeof(uint16_t));
    return median(values,state->peak_history_count);
}
static void remember_raw_peak(AcousticState* state,uint16_t raw_peak,uint16_t floor){
    // Confirm the preceding maximum only after a lower block arrives.
    if(state->rms_history_count>=4U && state->previous_raw_peak>=state->older_raw_peak &&
       state->previous_raw_peak>raw_peak && state->previous_raw_peak>state->previous_raw_floor){
        const uint16_t excess=state->previous_raw_peak-state->previous_raw_floor;
        state->peak_history[state->peak_history_write]=excess;
        state->peak_history_write=(state->peak_history_write+1U)%PULSE_PEAK_HISTORY;
        if(state->peak_history_count<PULSE_PEAK_HISTORY)++state->peak_history_count;
    }
    state->older_raw_peak=state->previous_raw_peak;
    state->previous_raw_peak=raw_peak;
    state->previous_raw_floor=floor;
}
static void impulse(AcousticState* state,uint16_t raw_peak,uint16_t rms,
                    const uint16_t* data,uint16_t n,const uint32_t* bands){
    const uint16_t floor=recent_floor(state);
    // Freeze the reference during a run of qualifying raw peaks.
    const uint16_t ref=(state->active || state->pulse_rejected)?state->pulse_floor:floor;
    const bool above=state->rms_history_count>=3U && raw_peak>=raw_threshold(ref);
    if(!above){
        if(state->active){
            // The first nonqualifying block closes the run, but does not
            // count toward the minimum support after its peak.
            const uint16_t width=state->blocks-state->pulse_start;
            const uint16_t trailing=state->blocks-state->current.time-1U;
            // Compare the completed maximum with the frozen second floor.
            // No additive margin or MAD multiplier; keep support blocks intact.
            const bool significant=(uint32_t)state->pulse_raw_peak>
                (uint32_t)state->pulse_floor+state->pulse_peak_floor;
            if(significant && width>=PULSE_MIN_DURATION_MS/16U && trailing>=PULSE_MIN_DECAY_MS/16U)
                add_pulse(state,state->blocks);
            else state->active=false;
        }
        state->pulse_rejected=false;
    }else if(!state->pulse_rejected){
        if(!state->active){
            state->active=true;
            state->pulse_floor=floor;
            state->pulse_peak_floor=recent_peak_floor(state);
            state->pulse_start=state->blocks;
            state->pulse_raw_peak=0;
            memset(&state->current,0,sizeof(state->current));
        }
        // Do not divide a sustained run into short pulses.
        if((uint16_t)(state->blocks-state->pulse_start)>=PULSE_MAX_DURATION_MS/16U){
            state->active=false;
            state->pulse_rejected=true;
        }else if(raw_peak>state->pulse_raw_peak){
            state->pulse_raw_peak=raw_peak;
            // Preserve the protocol's RMS level and block time units.
            state->current.rms=rms;
            state->current.time=state->blocks;
            state->current.freq=dominant(data,n);
            shares(bands,state->current.low,state->current.mid);
        }
    }
    remember_raw_peak(state,raw_peak,floor);
    state->rms_history[state->rms_history_write]=rms;
    state->rms_history_write=(state->rms_history_write+1U)%PULSE_FLOOR_BLOCKS;
    if(state->rms_history_count<PULSE_FLOOR_BLOCKS)++state->rms_history_count;
    state->previous_rms=rms;
}
bool acoustic_feed(AcousticState* state, const uint16_t* data,uint16_t n){
    if(!n || n>128 || state->samples_seen+n>state->interval*8UL || (n!=128 && state->samples_seen+n!=state->interval*8UL))return false;
    uint32_t energy=0, bands[3]={0,0,0};
    uint16_t raw_peak=0;
    for(uint16_t i=0;i<n;++i){
        uint16_t raw=data[i]; if(raw==0 || raw>=1023)state->clipping=true; if(raw>1023)raw=1023;
        int32_t x=(int32_t)raw*16;
        if(!state->initialized){state->dc=x;state->initialized=true;}
        state->dc+=((x-state->dc)*10)/256; // Approximate 50 Hz high-pass.
        int32_t ac=x-state->dc;
        state->lp1+=((ac-state->lp1)*61)/256; // Approximate 350 Hz crossover.
        state->lp2+=((ac-state->lp2)*150)/256; // Approximate 1200 Hz crossover; coarse bands.
        int16_t v=(int16_t)(ac/16), l=(int16_t)(state->lp1/16), m=(int16_t)((state->lp2-state->lp1)/16), h=(int16_t)((ac-state->lp2)/16);
        const uint16_t candidate=raw_front(state,v);
        if(candidate>raw_peak)raw_peak=candidate;
        energy+=(uint32_t)((int32_t)v*v);
        bands[0]+=(uint32_t)((int32_t)l*l);bands[1]+=(uint32_t)((int32_t)m*m);bands[2]+=(uint32_t)((int32_t)h*h);
    }
    uint16_t rms=root32(energy/n);
    impulse(state,raw_peak,rms,data,n,bands);
    // Scale energies before accumulation to avoid overflow in long windows.
    if(!state->active)for(uint8_t i=0;i<3;++i)state->band_sum[i]+=(bands[i]/n)/4;
    state->group[state->group_write]=level(rms);
    state->group_write=(state->group_write+1)&15;
    if(state->group_count<16)++state->group_count;
    state->samples_seen+=n;++state->blocks;
    if((state->blocks&15)==0)add_point(state);
    return true;
}
static uint16_t timecode(uint32_t ms,uint16_t step,uint16_t limit){return cap((ms+step/2)/step,limit);}
static uint8_t durcode(uint16_t blocks){uint16_t n=1;uint8_t k=0;while(k<7 && blocks>n){n<<=1;++k;}return k;}
bool acoustic_finish(AcousticState* state, uint8_t* p){
    if(state->samples_seen!=state->interval*8UL)return false;
    // An incomplete candidate has no confirmed fall; do not encode it.
    state->active=false;
    if(state->blocks&15)add_point(state);
    memset(p,0,20);
    uint16_t step=state->interval<=65520UL?16:48;
    put(p,0,22,state->start);put(p,25,1,state->clipping);
    uint16_t peak=0;
    for(uint16_t i=1;i<=state->points;++i)if(envelope_value(state,i)>envelope_value(state,peak))peak=i;
    uint8_t maxv=envelope_value(state,peak), threshold=(uint8_t)((maxv*181U+128)/256);
    uint16_t left=4095,right=4095;
    uint32_t center=envelope_time(state,peak);
    if(maxv){
        for(uint16_t i=peak;i>0;--i)if(envelope_value(state,i-1)<threshold){left=timecode(center-envelope_time(state,i-1),step,4094);break;}
        for(uint16_t i=peak+1;i<=state->points;++i)if(envelope_value(state,i)<threshold){right=timecode(envelope_time(state,i)-center,step,4094);break;}
    }
    put(p,26,8,state->start_level);put(p,34,8,state->last_level);put(p,42,8,maxv);put(p,50,12,timecode(center,step,4095));
    put(p,62,12,left);put(p,74,12,right);uint8_t l,m;shares(state->band_sum,l,m);put(p,86,6,l);put(p,92,6,m);
    if(!state->pulse_count)return true;
    uint32_t mean=state->pulse_count>1?(state->sum_period+(state->pulse_count-1)/2)/(state->pulse_count-1):0;
    uint32_t jitter=state->pulse_count>2 && mean ? (state->sum_jitter*255UL/(state->pulse_count-2))/mean:0;
    const AcousticPulse& a=state->best[0];
    if(state->pulse_count==1){
        put(p,98,2,1);put(p,100,12,timecode((uint32_t)a.time*16,step,4095));put(p,112,8,level(a.rms));
        put(p,120,8,cap(a.duration,255));put(p,128,7,cap(a.attack,127));put(p,135,7,cap(a.decay,127));
        put(p,142,6,a.freq);put(p,148,6,a.low);put(p,154,6,a.mid);
    }else if(state->pulse_count>=4 && jitter<=38){
        put(p,98,2,3);put(p,100,12,timecode((uint32_t)state->first_peak*16,step,4095));put(p,112,12,cap(mean,4095));
        put(p,124,8,cap(state->pulse_count,255));put(p,132,8,(state->sum_level+state->pulse_count/2)/state->pulse_count);put(p,140,8,cap(jitter,255));
        put(p,148,6,cap((state->sum_duration+state->pulse_count/2)/state->pulse_count,63));put(p,154,6,a.freq);
    }else{
        put(p,98,2,2);const AcousticPulse* x=&state->best[0];const AcousticPulse* y=&state->best[1];if(x->time>y->time){x=&state->best[1];y=&state->best[0];}
        put(p,100,12,timecode((uint32_t)x->time*16,step,4095));put(p,112,8,level(x->rms));put(p,120,6,x->freq);put(p,126,3,durcode(x->duration));
        put(p,129,12,timecode((uint32_t)y->time*16,step,4095));put(p,141,8,level(y->rms));put(p,149,6,y->freq);put(p,155,3,durcode(y->duration));put(p,158,2,cap(state->pulse_count-2,3));
    }
    return true;
}
