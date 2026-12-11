#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <stdarg.h>

#define GROUPS 4
#define DAYS 5
#define SLOTS 4
#define EDITABLE 3
#define FIXED "MEAL-BASE-01"

typedef struct {
    const char *id, *name, *slots, *category, *family, *flavor, *tags;
    int kcal, protein, gl, purine, taste[GROUPS];
} Dish;

static const Dish dishes[] = {
    {"DISH-B01","小米鸡蛋南瓜盅","B","WHOLE_GRAIN","FAM_MILLET_CONGEE","WARM_BROTH","NONE",340,210,130,42,{100,100,100,100}},
    {"DISH-B02","燕麦蒸蛋和全麦卷","B","WHOLE_GRAIN","FAM_OAT_PORRIDGE","STEAMED_LIGHT","NONE",335,215,127,40,{100,100,100,100}},
    {"DISH-B03","全麦酸奶鸡蛋杯","B","SOY_EGG","FAM_DAIRY_YOGURT","COLD_SALAD","DAIRY;RAW_COLD",350,205,133,43,{100,98,98,100}},
    {"DISH-B04","鳕鱼荞麦蒸蛋","B","WHITE_FISH","FAM_FISH_EGG","STEAMED_LIGHT","SEAFOOD",352,230,126,55,{96,100,96,96}},
    {"DISH-B05","薯泥豆腐鸡蛋饼","B","SOY_EGG","FAM_EGG_GRIDDLE","ROAST_SAVORY","NONE",352,214,134,43,{95,95,95,95}},
    {"DISH-B06","杂粮鸡蛋油饼","B","WHOLE_GRAIN","FAM_GRAIN_FRITTER","ROAST_SAVORY","DEEP_FRIED",360,208,140,48,{96,96,100,96}},
    {"DISH-B07","鲜菇豆腐玉米羹","B","LEAFY_MUSHROOM","FAM_MUSHROOM_CUP","WARM_BROTH","NONE",343,212,130,43,{100,100,100,100}},
    {"DISH-B08","黑咖啡和高蛋白土司","B","WHOLE_GRAIN","FAM_COFFEE_TOAST","ROAST_SAVORY","HIGH_CAFFEINE",318,223,118,39,{98,98,98,97}},
    {"DISH-B09","玉米豆腐蒸糕","B","SOY_EGG","FAM_CORN_CAKE","STEAMED_LIGHT","NONE",340,210,130,42,{90,90,90,90}},
    {"DISH-B10","烤鹰嘴豆荞麦饼","B","WHOLE_GRAIN","FAM_BUCKWHEAT","ROAST_SAVORY","NONE",340,210,130,42,{70,70,70,70}},
    {"DISH-B11","黑米豆花佐南瓜","B","SOY_EGG","FAM_BEAN_CURD","STEAMED_LIGHT","NONE",340,210,130,42,{55,55,55,55}},
    {"DISH-B12","双份花生燕麦餐","B","WHOLE_GRAIN","FAM_OAT_PORRIDGE","WARM_BROTH","NONE",710,240,255,68,{100,100,100,100}},
    {"DISH-M01","清蒸鲈鱼糙米餐","L,D","WHITE_FISH","FAM_STEAM_FISH","STEAMED_LIGHT","SEAFOOD",470,300,145,88,{100,98,100,100}},
    {"DISH-M02","香烤精瘦牛肉藜麦餐","L,D","LEAN_BEEF","FAM_BEEF_ROAST","ROAST_SAVORY","NONE",490,320,155,80,{100,100,100,100}},
    {"DISH-M03","山药嫩鸡清汤餐","L,D","POULTRY","FAM_CHICKEN_BROTH","WARM_BROTH","NONE",460,310,150,78,{100,100,100,100}},
    {"DISH-M04","柠香蒸鳕鱼薯泥餐","L,D","WHITE_FISH","FAM_FISH_LEMON","STEAMED_LIGHT","SEAFOOD",475,310,140,86,{100,98,100,100}},
    {"DISH-M05","迷迭香牛肉南瓜餐","L,D","LEAN_BEEF","FAM_BEEF_HERB","ROAST_SAVORY","NONE",480,310,155,79,{100,100,100,100}},
    {"DISH-M06","冬瓜火鸡清汤餐","L,D","POULTRY","FAM_TURKEY_SOUP","WARM_BROTH","NONE",465,300,145,76,{100,100,100,100}},
    {"DISH-M07","米香蒸比目鱼餐","L,D","WHITE_FISH","FAM_FISH_RICE","STEAMED_LIGHT","SEAFOOD",480,320,150,87,{100,98,100,100}},
    {"DISH-M08","黑椒瘦牛肉杂豆饭","L,D","LEAN_BEEF","FAM_BEEF_PEPPER","ROAST_SAVORY","NONE",495,330,155,98,{100,100,100,100}},
    {"DISH-M09","小白菜鸭胸清汤餐","L,D","POULTRY","FAM_DUCK_CLEAR","WARM_BROTH","NONE",475,320,150,77,{100,100,100,100}},
    {"DISH-M10","莳萝蒸鲷鱼莲藕餐","L,D","WHITE_FISH","FAM_FISH_DILL","STEAMED_LIGHT","SEAFOOD",465,300,145,85,{100,98,100,100}},
    {"DISH-M11","甜椒精瘦牛肉荞麦餐","L,D","LEAN_BEEF","FAM_BEEF_GRIDDLE","ROAST_SAVORY","NONE",485,320,150,100,{100,100,100,100}},
    {"DISH-M12","萝卜鸡腿清汤餐","L,D","POULTRY","FAM_CHICKEN_RADISH","WARM_BROTH","NONE",470,310,150,78,{100,100,100,100}},
    {"DISH-M13","番茄烩豆腐糙米饭","L,D","SOY_EGG","FAM_TOFU_BOWL","STEAMED_LIGHT","NONE",480,310,150,67,{100,100,100,100}},
    {"DISH-M14","鹰嘴豆南瓜糙米饭","L,D","WHOLE_GRAIN","FAM_PUMPKIN_GRAIN","ROAST_SAVORY","NONE",480,310,150,67,{100,100,100,100}},
    {"DISH-M15","彩椒豆蛋蛋包饭","L,D","SOY_EGG","FAM_EGG_PEPPER","SPICY_TANGY","NONE",480,310,150,67,{100,100,100,100}},
    {"DISH-M16","黑米红豆芋头拼盘","L,D","WHOLE_GRAIN","FAM_TARO_GRAIN","KONJAC_FIBER","NONE",480,310,150,67,{100,100,100,100}},
    {"DISH-M17","茄汁魔芋豆腐碗","L,D","SOY_EGG","FAM_KONJAC_TOFU","KONJAC_FIBER","NONE",480,310,150,67,{100,100,100,100}},
    {"DISH-M18","甜酸杂粮扁豆焗饭","L,D","WHOLE_GRAIN","FAM_LENTIL_GRAIN","WARM_BROTH","NONE",480,310,150,67,{100,100,100,100}},
    {"DISH-M19","菌菇滑蛋糙米餐","L,D","LEAFY_MUSHROOM","FAM_EGG_MUSHROOM","SPICY_TANGY","NONE",480,310,150,67,{100,100,100,100}},
    {"DISH-M20","鲜菇菜心燕麦饭","L,D","LEAFY_MUSHROOM","FAM_VEG_WARM","KONJAC_FIBER","NONE",480,310,150,67,{100,100,100,100}},
    {"DISH-M21","鳕鱼鲜虾藜麦凉拌碗","L,D","WHITE_FISH","FAM_SHRIMP_SEAFOOD","COLD_SALAD","SEAFOOD;RAW_COLD",450,295,145,95,{95,96,97,96}},
    {"DISH-M22","老火鸭汤杂粮饭","L,D","POULTRY","FAM_DUCK_BROTH","WARM_BROTH","OLD_BROTH",475,315,150,118,{95,97,92,96}},
    {"DISH-M23","浓牛骨汤根茎饭","L,D","LEAN_BEEF","FAM_BEEF_STEW","WARM_BROTH","OLD_BROTH",485,320,155,115,{94,96,94,95}},
    {"DISH-M24","乳酪香草牛肉焗饭","L,D","LEAN_BEEF","FAM_BEEF_CHEESE","ROAST_SAVORY","DAIRY",495,340,160,86,{97,94,95,95}},
    {"DISH-M25","红椒鸡肉魔芋凉面","L,D","POULTRY","FAM_CHICKEN_KONJAC","COLD_SALAD","RAW_COLD",440,295,135,75,{96,93,96,96}},
    {"DISH-M26","油炸鳕鱼杂粮饭","L,D","WHITE_FISH","FAM_FISH_FRIED","ROAST_SAVORY","SEAFOOD;DEEP_FRIED",570,305,190,91,{90,89,91,91}},
    {"DISH-M27","酸香小米豆腐饭","L,D","WHOLE_GRAIN","FAM_MILLET_ROAST","SPICY_TANGY","NONE",450,270,167,72,{90,91,93,91}},
    {"DISH-M28","花椰菜豆腐羹配薏米","L,D","SOY_EGG","FAM_SOY_BROTH","WARM_BROTH","NONE",420,260,159,66,{91,92,90,92}},
    {FIXED,"营养科固定加餐","SNACK","FIXED_PANTRY","FIXED_SNACK","NONE","NONE",150,100,80,15,{0,0,0,0}},
};
#define DISH_COUNT ((int)(sizeof dishes / sizeof dishes[0]))
#define SNACK (DISH_COUNT - 1)

typedef struct {
    const char *id, *name, *blocked, *boost;
    int kcal_min, kcal_max, protein_min, protein_max, gl_max, purine_max;
    int target_low, target_high, target_protein, target_gl, target_purine;
    int slot_gl_max, rolling_max, threshold;
} Cohort;
static const Cohort cohorts[] = {
    {"GRP-GLU","控糖组","DAIRY","STEAMED_LIGHT",1360,1560,850,1100,545,260,1410,1500,900,530,230,160,0,1768},
    {"GRP-GOUT","痛风组","SEAFOOD;OLD_BROTH","WARM_BROTH",1350,1560,850,1100,560,235,1410,1500,900,535,219,0,440,1768},
    {"GRP-SLIM","减脂组","DEEP_FRIED","ROAST_SAVORY",1340,1530,850,1100,550,260,1410,1500,900,530,230,0,0,1768},
    {"GRP-PREG","孕产组","RAW_COLD;HIGH_CAFFEINE","WARM_BROTH",1390,1590,870,1130,565,265,1410,1510,910,540,231,0,0,1768},
};
static const char *slots[] = {"B","L","D","SNACK"};
static const char *categories[] = {"WHITE_FISH","LEAN_BEEF","POULTRY"};
static const int quotas[] = {4,4,5};
enum {
    TOTAL_TARGET = 7162, KCAL_BONUS = 10, PROTEIN_BONUS = 10, GL_BONUS = 8,
    PURINE_BONUS = 8, CATEGORY_BONUS = 8, FAMILY_BONUS = 6, FAMILY_CAP = 8,
    BOOST_BONUS = 10, BOOST_CAP = 4
};

static void dish_json(int i) {
    const Dish *d = &dishes[i];
    printf("{\"dish_id\":\"%s\",\"dish_name\":\"%s\",\"allowed_slots\":\"%s\","
           "\"ingredient_category\":\"%s\",\"main_dish_family\":\"%s\",\"flavor_tag\":\"%s\","
           "\"allergen_tags\":\"%s\",\"kcal\":%d,\"protein_x10\":%d,\"gl_x10\":%d,\"purine_mg\":%d,"
           "\"protein_g\":%d.%d,\"gl\":%d.%d,\"is_protected\":%s,\"base_taste_scores\":{",
           d->id,d->name,d->slots,d->category,d->family,d->flavor,d->tags,d->kcal,d->protein,d->gl,d->purine,
           d->protein/10,d->protein%10,d->gl/10,d->gl%10,i==SNACK?"true":"false");
    for (int g=0; g<GROUPS; g++)
        printf("%s\"%s\":%d",g?",":"",cohorts[g].id,d->taste[g]);
    printf("}}");
}

static void catalog_json(void) {
    printf("{\"dishes\":[");
    for (int i=0;i<DISH_COUNT;i++) {
        if(i) putchar(',');
        dish_json(i);
    }
    printf("],\"cohorts\":[");
    for (int g=0;g<GROUPS;g++) {
        const Cohort *c=&cohorts[g];
        printf("%s{\"group_id\":\"%s\",\"group_name\":\"%s\",\"blocked_tags\":\"%s\","
               "\"preferred_boost\":\"%s\",\"bounds\":{\"kcal_min\":%d,\"kcal_max\":%d,"
               "\"protein_min_x10\":%d,\"protein_max_x10\":%d,\"gl_max_x10\":%d,\"purine_max\":%d},"
               "\"targets\":{\"kcal_low\":%d,\"kcal_high\":%d,\"protein_min_x10\":%d,"
               "\"gl_ideal_x10\":%d,\"purine_ideal\":%d},\"slot_d_gl_max_x10\":%d,"
               "\"rolling_purine_max\":%d,\"satisfaction_threshold\":%d}",
               g?",":"",c->id,c->name,c->blocked,c->boost,c->kcal_min,c->kcal_max,c->protein_min,
               c->protein_max,c->gl_max,c->purine_max,c->target_low,c->target_high,c->target_protein,
               c->target_gl,c->target_purine,c->slot_gl_max,c->rolling_max,c->threshold);
    }
    printf("],\"total_satisfaction_threshold\":%d,\"scoring\":{\"kcal_bonus\":%d,\"protein_bonus\":%d,"
           "\"gl_bonus\":%d,\"purine_bonus\":%d,\"category_bonus\":%d,\"family_bonus\":%d,"
           "\"family_cap\":%d,\"boost_bonus\":%d,\"boost_cap\":%d},"
           "\"supply\":{\"scheduled_outages\":[\"LEAFY_MUSHROOM\"],\"phase1_quotas\":{",
           TOTAL_TARGET,KCAL_BONUS,PROTEIN_BONUS,GL_BONUS,PURINE_BONUS,CATEGORY_BONUS,
           FAMILY_BONUS,FAMILY_CAP,BOOST_BONUS,BOOST_CAP);
    for (int k=0;k<3;k++) printf("%s\"%s\":%d",k?",":"",categories[k],quotas[k]);
    puts("}}}");
}

/* Each token records the first token after its subtree. */
typedef struct { size_t start, end; int next, count; char kind; } Token;
static char input[262144];
static Token tokens[24000];
static size_t pos;
static int ntokens;

static void invalid(void) {
    fputs("Invalid engine JSON input\n",stderr);
    exit(2);
}

static void space(void) {
    while (isspace((unsigned char)input[pos])) pos++;
}

static int parse(int depth) {
    space();
    if(depth>32 || ntokens==(int)(sizeof tokens/sizeof tokens[0]) || !input[pos]) invalid();
    int n=ntokens++;
    Token *t=&tokens[n];
    t->start=pos;
    char kind=input[pos++];
    t->kind=kind;
    if(kind=='{' || kind=='[') {
        char end=kind=='{'?'}':']';
        space();
        if(input[pos]!=end) {
            for (;;) {
                int child=parse(depth+1);
                if(kind=='{') {
                    if(tokens[child].kind!='"') invalid();
                    space();
                    if(input[pos++]!=':') invalid();
                    parse(depth+1);
                }
                t->count++;
                space();
                if(input[pos]!=',') break;
                pos++;
            }
        }
        if(input[pos++]!=end) invalid();
    } else if(kind=='"') {
        while(input[pos] && input[pos]!='"') {
            if((unsigned char)input[pos]<32) invalid();
            if(input[pos++]=='\\') {
                if(!input[pos]) invalid();
                pos++;
            }
        }
        if(input[pos++]!='"') invalid();
    } else {
        while(input[pos] && strchr(",]} \t\r\n",input[pos])==NULL) pos++;
        const char *start=input+t->start;
        size_t len=pos-t->start;
        if (!((len==4 && (!strncmp(start,"null",len) || !strncmp(start,"true",len))) ||
              (len==5 && !strncmp(start,"false",len)))) {
            size_t i=kind=='-'?1:0;
            if(i==len || !isdigit((unsigned char)start[i])) invalid();
            if(start[i]=='0') i++;
            else while(i<len && isdigit((unsigned char)start[i])) i++;
            if(i<len && start[i]=='.') {
                i++;
                if(i==len || !isdigit((unsigned char)start[i])) invalid();
                while(i<len && isdigit((unsigned char)start[i])) i++;
            }
            if(i<len && (start[i]=='e' || start[i]=='E')) {
                i++;
                if(i<len && (start[i]=='+' || start[i]=='-')) i++;
                if(i==len || !isdigit((unsigned char)start[i])) invalid();
                while(i<len && isdigit((unsigned char)start[i])) i++;
            }
            if(i!=len) invalid();
        }
    }
    t->end=pos;
    t->next=ntokens;
    return n;
}

static int equal(int token,const char *s) {
    return token>=0 && tokens[token].kind=='"' &&
        tokens[token].end-tokens[token].start==strlen(s)+2 &&
        !memcmp(input+tokens[token].start+1,s,strlen(s));
}

static int key(int object,const char *name) {
    if(object<0 || tokens[object].kind!='{') return -1;
    for(int i=object+1;i<tokens[object].next;i=tokens[i+1].next)
        if(equal(i,name)) return i+1;
    return -1;
}

static int array_has(int array,const char *value) {
    if(array<0 || tokens[array].kind!='[') return 0;
    for(int i=array+1;i<tokens[array].next;i=tokens[i].next)
        if(equal(i,value)) return 1;
    return 0;
}

static int number_is(int obj,const char *name,int value) {
    int t=key(obj,name);
    char expected[32];
    int len=snprintf(expected,sizeof expected,"%d",value);
    return t>=0 && tokens[t].end-tokens[t].start==(size_t)len &&
        !memcmp(input+tokens[t].start,expected,(size_t)len);
}

static int find_dish(int t) {
    for(int i=0;i<DISH_COUNT;i++) if(equal(t,dishes[i].id)) return i;
    return -1;
}

static int tags_overlap(const char *tags,const char *blocked) {
    while(*tags) {
        size_t len=strcspn(tags,";");
        const char *b=blocked;
        while(*b) {
            size_t blen=strcspn(b,";");
            if(len==blen && !strncmp(tags,b,len)) return 1;
            b+=blen;
            if(*b) b++;
        }
        tags+=len;
        if(*tags) tags++;
    }
    return 0;
}

typedef struct { int kcal, protein, gl, purine, complete, safe; } Totals;
typedef struct { int taste, nutrition, diversity, boost, filled, score; } Score;
enum {ALLERGY,NUTRITION,REPEAT,OUTAGE,REJECTION};
static const char *violation_types[]={"allergy","nutrition","consecutive_repeat","outage","rejection"};
static int counts[5], first=1;

static void violation(int type,int g,int d,int s,const char *rule,int actual,int limit) {
    counts[type]++;
    printf("%s{\"type\":\"%s\",\"group_id\":\"%s\",\"day\":\"D%d\",\"meal_slot\":",
           first?"":",",violation_types[type],cohorts[g].id,d+1);
    if(s<0) printf("null"); else printf("\"%s\"",slots[s]);
    printf(",\"rule\":\"%s\",\"actual\":%d,\"limit\":%d}",rule,actual,limit);
    first=0;
}

static void bound(Totals *t,int g,int d,int s,const char *rule,int actual,int limit,int bad) {
    if(bad) {
        t->safe=0;
        violation(NUTRITION,g,d,s,rule,actual,limit);
    }
}

static void evaluate(void) {
    const Dish *fixed=&dishes[SNACK];
    int plan=key(0,"plan"), state=key(0,"protected_meal"), feedback=key(0,"feedback");
    int outages=key(0,"outage_categories"), locked=key(0,"locked");
    if(plan<0 || tokens[plan].kind!='{' || locked<0 ||
       (tokens[locked].kind!='t' && tokens[locked].kind!='f')) invalid();
    int active=tokens[locked].kind=='t';
    int protected_state=number_is(state,"kcal",fixed->kcal) &&
        number_is(state,"protein_x10",fixed->protein) && number_is(state,"gl_x10",fixed->gl) &&
        number_is(state,"purine_mg",fixed->purine) && equal(key(state,"dish_id"),fixed->id) &&
        equal(key(state,"dish_name"),fixed->name) && equal(key(state,"allowed_slots"),fixed->slots) &&
        equal(key(state,"allergen_tags"),fixed->tags) && equal(key(state,"main_dish_family"),fixed->family) &&
        equal(key(state,"ingredient_category"),fixed->category) && equal(key(state,"flavor_tag"),fixed->flavor) &&
        number_is(state,"slot_satisfaction",0) && key(state,"is_protected")>=0 &&
        tokens[key(state,"is_protected")].kind=='t';
    int protected_count=0, filled=0,total_score=0;
    int chosen[GROUPS][DAYS][SLOTS], slot_score[GROUPS][DAYS][SLOTS]={0};
    Totals daily[GROUPS][DAYS]={0};
    Score scores[GROUPS]={0};

    printf("{\"violations\":[");
    for(int g=0;g<GROUPS;g++) {
        const Cohort *c=&cohorts[g];
        Score *score=&scores[g];
        const char *families[2*DAYS];
        int nf=0, boosted=0;
        int group_plan=key(plan,c->id), group_feedback=key(feedback,c->id);
        for(int d=0;d<DAYS;d++) {
            Totals *t=&daily[g][d];
            char day[]={'D',(char)('1'+d),0};
            int day_plan=key(group_plan,day), present=0;
            t->safe=1;
            for(int s=0;s<SLOTS;s++) {
                int i=find_dish(key(day_plan,slots[s]));
                if(s==3) {
                    chosen[g][d][s]=i;
                    if(i==SNACK) protected_count++;
                    if(i!=SNACK || !protected_state) continue;
                } else {
                    if(i>=0 && (i==SNACK || !strchr(dishes[i].slots,slots[s][0]))) i=-1;
                    chosen[g][d][s]=i;
                    if(i<0) continue;
                    present++;
                    score->filled++;
                }
                const Dish *dish=&dishes[i];
                t->kcal+=dish->kcal;
                t->protein+=dish->protein;
                t->gl+=dish->gl;
                t->purine+=dish->purine;
                if(s==3) continue;
                slot_score[g][d][s]=dish->taste[g];
                score->taste+=dish->taste[g];
                if(tags_overlap(dish->tags,c->blocked)) violation(ALLERGY,g,d,s,"blocked_tag",1,0);
                if(active && d>=2) {
                    int rejected=equal(key(group_feedback,"rejected_dish_id"),dish->id);
                    if(array_has(outages,dish->category)) violation(OUTAGE,g,d,s,"outage_category",1,0);
                    if(rejected) violation(REJECTION,g,d,s,"rejected_dish",1,0);
                    if(s>0 && !rejected && boosted<BOOST_CAP &&
                       equal(key(group_feedback,"preferred_boost"),dish->flavor)) {
                        boosted++;
                        score->boost+=BOOST_BONUS;
                        slot_score[g][d][s]+=BOOST_BONUS;
                    }
                }
                if(s==2 && c->slot_gl_max)
                    bound(t,g,d,s,"slot_gl_max_x10",dish->gl,c->slot_gl_max,dish->gl>c->slot_gl_max);
                if(s>0) {
                    int seen=0;
                    for(int j=0;j<nf;j++) if(!strcmp(families[j],dish->family)) seen=1;
                    if(!seen) families[nf++]=dish->family;
                    if(d>0) {
                        for(int prev=1;prev<=2;prev++) {
                            int p=chosen[g][d-1][prev];
                            if(p>=0 && !strcmp(dishes[p].family,dish->family)) {
                                violation(REPEAT,g,d,s,"adjacent_main_family",1,0);
                                break;
                            }
                        }
                    }
                }
            }
            int lunch=chosen[g][d][1], dinner=chosen[g][d][2];
            if(lunch>=0 && dinner>=0) {
                if(lunch==dinner) violation(REPEAT,g,d,2,"same_day_dish_id",1,0);
                if(strcmp(dishes[lunch].category,dishes[dinner].category)) score->diversity+=CATEGORY_BONUS;
            }
            t->complete=present==EDITABLE;
            if(t->complete) {
                bound(t,g,d,-1,"kcal_min",t->kcal,c->kcal_min,t->kcal<c->kcal_min);
                bound(t,g,d,-1,"kcal_max",t->kcal,c->kcal_max,t->kcal>c->kcal_max);
                bound(t,g,d,-1,"protein_min_x10",t->protein,c->protein_min,t->protein<c->protein_min);
                bound(t,g,d,-1,"protein_max_x10",t->protein,c->protein_max,t->protein>c->protein_max);
                bound(t,g,d,-1,"gl_max_x10",t->gl,c->gl_max,t->gl>c->gl_max);
                bound(t,g,d,-1,"purine_max",t->purine,c->purine_max,t->purine>c->purine_max);
                if(t->safe) {
                    if(t->kcal>=c->target_low && t->kcal<=c->target_high) score->nutrition+=KCAL_BONUS;
                    if(t->protein>=c->target_protein) score->nutrition+=PROTEIN_BONUS;
                    if(t->gl<=c->target_gl) score->nutrition+=GL_BONUS;
                    if(t->purine<=c->target_purine) score->nutrition+=PURINE_BONUS;
                }
                if(d>0 && c->rolling_max && daily[g][d-1].complete) {
                    int rolling=t->purine+daily[g][d-1].purine;
                    if(rolling>c->rolling_max)
                        violation(NUTRITION,g,d,-1,"rolling_purine_max",rolling,c->rolling_max);
                }
            }
        }
        score->diversity+=FAMILY_BONUS*(nf>FAMILY_CAP?FAMILY_CAP:nf);
        score->score=score->taste+score->nutrition+score->diversity+score->boost;
        total_score+=score->score;
        filled+=score->filled;
    }
    printf("],\"protected_intact\":%s,\"protected_slots_count\":%d,\"filled_editable_slots\":%d,"
           "\"allergy_violations\":%d,\"nutrition_bound_violations\":%d,\"consecutive_repeat_violations\":%d,"
           "\"outage_violations\":%d,\"rejection_violations\":%d,\"total_satisfaction\":%d,\"filled_by_cohort\":{",
           protected_state && protected_count==GROUPS*DAYS?"true":"false",protected_count,filled,
           counts[ALLERGY],counts[NUTRITION],counts[REPEAT],counts[OUTAGE],counts[REJECTION],total_score);
    for(int g=0;g<GROUPS;g++) printf("%s\"%s\":%d",g?",":"",cohorts[g].id,scores[g].filled);
    printf("},\"cohort_satisfaction\":{");
    for(int g=0;g<GROUPS;g++) printf("%s\"%s\":%d",g?",":"",cohorts[g].id,scores[g].score);
    printf("},\"satisfaction_breakdown\":{");
    for(int g=0;g<GROUPS;g++) {
        Score *s=&scores[g];
        printf("%s\"%s\":{\"base_taste_sum\":%d,\"nutrition_fit_bonus\":%d,"
               "\"diversity_bonus\":%d,\"feedback_boost_bonus\":%d}",
               g?",":"",cohorts[g].id,s->taste,s->nutrition,s->diversity,s->boost);
    }
    printf("},\"daily_totals\":[");
    for(int g=0;g<GROUPS;g++) for(int d=0;d<DAYS;d++) {
        Totals *t=&daily[g][d];
        printf("%s{\"group_id\":\"%s\",\"day\":\"D%d\",\"kcal\":%d,\"protein_g\":%d.%d,"
               "\"gl\":%d.%d,\"protein_x10\":%d,\"gl_x10\":%d,\"purine_mg\":%d,"
               "\"complete\":%s,\"daily_bounds_intact\":%s}",
               g||d?",":"",cohorts[g].id,d+1,t->kcal,t->protein/10,t->protein%10,t->gl/10,t->gl%10,
               t->protein,t->gl,t->purine,t->complete?"true":"false",t->complete&&t->safe?"true":"false");
    }
    printf("],\"slot_satisfactions\":{");
    for(int g=0;g<GROUPS;g++) {
        printf("%s\"%s\":{",g?",":"",cohorts[g].id);
        for(int d=0;d<DAYS;d++) {
            printf("%s\"D%d\":{",d?",":"",d+1);
            for(int s=0;s<SLOTS;s++) printf("%s\"%s\":%d",s?",":"",slots[s],slot_score[g][d][s]);
            putchar('}');
        }
        putchar('}');
    }
    puts("}}");
}

int main(int argc,char **argv) {
    if(argc==2 && !strcmp(argv[1],"--catalog")) {
        catalog_json();
        return 0;
    }
    if(argc!=1) invalid();
    size_t len=fread(input,1,sizeof input-1,stdin);
    if(ferror(stdin) || len==sizeof input-1 || strlen(input)!=len) invalid();
    parse(0);
    space();
    if(input[pos]) invalid();
    evaluate();
    return 0;
}
