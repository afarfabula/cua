/* Live sports ad scheduling: stdin is 48 brand numbers, ordered quarter/channel/slot.
   0 means empty, 1..10 brands, 11 protected PSA. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
#define N 48
static int cat(int b) { return b > 0 && b <= 10 ? (b-1)/2 : -1; }
static double audience(int q,int c,int s) {
    static const double base[3]={1.40,1.05,0.82};
    static const double factor[4][4]={{1.0,.94,.81,.96},{.99,.46,.88,1.03},{.76,.43,.90,1.06},{1.12,1.05,.85,1.23}};
    return base[c]*factor[q][s];
}
static double rate(int b) { static const double r[11]={0,145,132,142,128,139,125,136,124,133,122}; return r[b]; }
int main(int argc,char **argv) {
    int a[N], counts[11]={0}, collisions=0, fatigue=0, i,q,c,s,b; double gross=0,exposure[11]={0};
    if(argc!=2 || (strcmp(argv[1],"evaluate") && strcmp(argv[1],"backfill"))) return 2;
    for(i=0;i<N;i++) if(scanf("%d",&a[i])!=1 || a[i]<0 || a[i]>11) return 3;
    if(!strcmp(argv[1],"backfill")) {
        for(i=0;i<N;i++) if(a[i]>=1 && a[i]<=10) counts[a[i]]++;
        for(i=0;i<N;i++) if(a[i]==0) { q=i/12;c=(i%12)/4;s=i%4; b=1+2*((q+s+c)%5)+(counts[1+2*((q+s+c)%5)]>counts[2+2*((q+s+c)%5)]); a[i]=b; counts[b]++; }
        for(i=0;i<N;i++) printf("%d%c",a[i],i==N-1?'\n':' ');
        return 0;
    }
    memset(counts,0,sizeof counts);
    for(i=0;i<N;i++) {
        q=i/12;c=(i%12)/4;s=i%4;b=a[i];
        if(b<1 || b>10) continue;
        counts[b]++;
        double decay=counts[b]<=5 ? 1.0 : pow(.78,counts[b]-5);
        if(counts[b]>5) fatigue++;
        double imp=audience(q,c,s)*decay;
        exposure[b]+=imp; gross+=imp*rate(b);
        if(s>0 && cat(a[i-1])==cat(b)) collisions++;
        if(s==0 && q>0 && cat(a[i-12+3])==cat(b)) collisions++;
        for(int d=0;d<c;d++) if(cat(a[q*12+d*4+s])==cat(b)) collisions++;
    }
    printf("{\"gross\":%.6f,\"collisions\":%d,\"fatigue\":%d,\"penalty\":%.6f,\"net\":%.6f,\"exposure\":[",gross,collisions,fatigue,collisions*1000.0+fatigue*1000.0,gross-collisions*1000.0-fatigue*1000.0);
    for(b=1;b<=10;b++) printf("%.6f%c",exposure[b],b==10?']':',');
    printf("}\n"); return 0;
}
