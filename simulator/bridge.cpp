#ifndef ARDUINO
#include "acoustic.h"
#include <new>
#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif
extern "C" {
EXPORT void* processor_create(){AcousticState* p=new(std::nothrow) AcousticState; if(p)acoustic_init(p); return p;}
EXPORT void processor_destroy(void* p){delete static_cast<AcousticState*>(p);}
EXPORT int processor_begin(void* p,uint32_t interval,uint32_t start){return p && acoustic_begin(static_cast<AcousticState*>(p),interval,start);}
EXPORT int processor_feed(void* p,const uint16_t* data,uint16_t n){return p && acoustic_feed(static_cast<AcousticState*>(p),data,n);}
EXPORT int processor_finish(void* p,uint8_t* data){return p && acoustic_finish(static_cast<AcousticState*>(p),data);}
// Host-only diagnostic replay: identical fixed-point filter and RMS arithmetic.
EXPORT void reference_blocks(const uint16_t* data, uint32_t count, int32_t* state,
                             uint8_t* levels, uint32_t* energies){
    int32_t dc=state[0],lp1=state[1],lp2=state[2];
    for(uint32_t off=0,j=0;off<count;off+=128,++j){
        uint16_t n=(count-off<128)?(uint16_t)(count-off):128;
        uint32_t e=0,a=0,b=0,c=0;
        for(uint16_t i=0;i<n;++i){
            int32_t x=(int32_t)data[off+i]*16;
            if(!state[3]){dc=x;state[3]=1;}
            dc+=((x-dc)*10)/256;int32_t ac=x-dc;
            lp1+=((ac-lp1)*61)/256;lp2+=((ac-lp2)*150)/256;
            int32_t z=ac/16,l=lp1/16,m=(lp2-lp1)/16,h=(ac-lp2)/16;
            e+=z*z;a+=l*l;b+=m*m;c+=h*h;
        }
        uint32_t x=e/n,r=0,bit=1UL<<30;
        while(bit>x)bit>>=2;
        while(bit){if(x>=r+bit){x-=r+bit;r=(r>>1)+bit;}else r>>=1;bit>>=2;}
        levels[j]=(uint8_t)(r>=510?255:(r+1)/2);
        energies[3*j]=a;energies[3*j+1]=b;energies[3*j+2]=c;
    }
    state[0]=dc;state[1]=lp1;state[2]=lp2;
}
EXPORT uint32_t processor_size(){return sizeof(AcousticState);}
}
#endif
