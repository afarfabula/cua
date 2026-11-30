#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define INIT 153330640u
#define N (1u<<19)
static const int value[12]={125,85,165,95,145,210,110,180,90,155,235,130};
static uint32_t box[12]; static int free_e[19], deposit[31];
static int diff[2][N], best[2][N], opt[N], moveopt[N];
static uint32_t expand(unsigned s){uint32_t m=INIT; for(int i=0;i<19;i++) if(s&(1u<<i))m|=1u<<free_e[i]; return m;}
static int gain(uint32_t m,int e){int x=0; uint32_t n=m|(1u<<e); for(int b=0;b<12;b++)if((m&box[b])!=box[b]&&(n&box[b])==box[b])x+=value[b];return x;}
/* Exact weighted zero-sum continuation; deposits are charged to the claimant. */
static int solve_diff(unsigned s,int turn){if(s==N-1)return 0; if(diff[turn][s]!=-999999)return diff[turn][s];uint32_t m=expand(s); int res=turn?-999999:999999, choice=-1;for(int i=0;i<19;i++)if(!(s&(1u<<i))){int e=free_e[i],g=gain(m,e),d=deposit[e],t=g?turn:1-turn;int q=(turn?g-d:d-g)+solve_diff(s|(1u<<i),t);if((turn&&q>res)||(!turn&&q<res)){res=q;choice=e;}}best[turn][s]=choice;return diff[turn][s]=res;}
/* Exact maximization of OUR profit against the fixed rival policy. */
static int solve_our(unsigned s){if(s==N-1)return 0;if(opt[s]!=-999999)return opt[s];uint32_t m=expand(s);int res=-999999,choice=-1;for(int i=0;i<19;i++)if(!(s&(1u<<i))){int e=free_e[i],g=gain(m,e),v=g-deposit[e];unsigned n=s|(1u<<i);if(!g){while(n!=N-1){int re=best[0][n];if(re<0){solve_diff(n,0);re=best[0][n];}uint32_t rm=expand(n);int rg=gain(rm,re),j=0;while(free_e[j]!=re)j++;n|=1u<<j;if(!rg)break;}}v+=solve_our(n);if(v>res){res=v;choice=e;}}moveopt[s]=choice;return opt[s]=res;}
int main(int argc,char**argv){for(int r=0;r<3;r++)for(int c=0;c<4;c++){int b=r*4+c;box[b]=(1u<<(r*4+c))|(1u<<((r+1)*4+c))|(1u<<(16+r*5+c))|(1u<<(17+r*5+c));}int k=0;for(int e=0;e<31;e++){deposit[e]=3+2*(e%4);if(!(INIT&(1u<<e)))free_e[k++]=e;}for(unsigned s=0;s<N;s++){opt[s]=-999999;for(int t=0;t<2;t++){diff[t][s]=-999999;best[t][s]=-1;}}if(argc<2)return 2;unsigned mask=argc>2?(unsigned)strtoul(argv[2],0,10):INIT,s=0;for(int i=0;i<19;i++)if(mask&(1u<<free_e[i]))s|=1u<<i;if(!strcmp(argv[1],"rival")){solve_diff(s,0);printf("%d\n",best[0][s]);}else if(!strcmp(argv[1],"best")){int v=solve_our(s);printf("%d %d\n",moveopt[s],v);}else if(!strcmp(argv[1],"gain")&&argc>3){int e=atoi(argv[3]);printf("%d %d\n",gain(mask,e),deposit[e]);}else return 2;return 0;}
