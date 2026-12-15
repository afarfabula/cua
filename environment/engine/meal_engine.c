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
    int kcal, protein, gl, purine, fiber, sodium, warmth;
} Dish;

static const Dish dishes[] = {
    {"DISH-B01","小米鸡蛋南瓜盅","B","WHOLE_GRAIN","FAM_MILLET_CONGEE","WARM_BROTH","NONE",340,210,130,42,75,180,7},
    {"DISH-B02","燕麦蒸蛋和全麦卷","B","WHOLE_GRAIN","FAM_OAT_PORRIDGE","STEAMED_LIGHT","NONE",340,215,125,40,60,240,4},
    {"DISH-B03","全麦酸奶鸡蛋杯","B","SOY_EGG","FAM_DAIRY_YOGURT","COLD_SALAD","DAIRY;RAW_COLD",350,205,135,43,20,260,3},
    {"DISH-B04","鳕鱼荞麦蒸蛋","B","WHITE_FISH","FAM_FISH_EGG","STEAMED_LIGHT","SEAFOOD",350,230,125,55,65,240,3},
    {"DISH-B05","薯泥豆腐鸡蛋饼","B","SOY_EGG","FAM_EGG_GRIDDLE","ROAST_SAVORY","NONE",350,215,135,43,80,400,3},
    {"DISH-B06","杂粮鸡蛋油饼","B","WHOLE_GRAIN","FAM_GRAIN_FRITTER","ROAST_SAVORY","DEEP_FRIED",360,210,140,48,60,180,4},
    {"DISH-B07","鲜菇豆腐玉米羹","B","LEAFY_MUSHROOM","FAM_MUSHROOM_CUP","WARM_BROTH","NONE",340,210,130,43,20,340,7},
    {"DISH-B08","黑咖啡和高蛋白土司","B","WHOLE_GRAIN","FAM_COFFEE_TOAST","ROAST_SAVORY","HIGH_CAFFEINE",320,225,120,39,55,360,5},
    {"DISH-B09","玉米豆腐蒸糕","B","SOY_EGG","FAM_CORN_CAKE","STEAMED_LIGHT","NONE",340,210,130,42,105,440,5},
    {"DISH-B10","烤鹰嘴豆荞麦饼","B","WHOLE_GRAIN","FAM_BUCKWHEAT","ROAST_SAVORY","NONE",340,210,130,42,15,480,7},
    {"DISH-B11","黑米豆花佐南瓜","B","SOY_EGG","FAM_BEAN_CURD","STEAMED_LIGHT","NONE",340,210,130,42,105,320,7},
    {"DISH-B12","双份花生燕麦餐","B","WHOLE_GRAIN","FAM_OAT_PORRIDGE","WARM_BROTH","NONE",710,240,255,68,20,280,7},
    {"DISH-M01","清蒸鲈鱼糙米餐","L,D","WHITE_FISH","FAM_STEAM_FISH","STEAMED_LIGHT","SEAFOOD",470,300,145,88,20,240,5},
    {"DISH-M02","香烤精瘦牛肉藜麦餐","L,D","LEAN_BEEF","FAM_BEEF_ROAST","ROAST_SAVORY","NONE",490,320,155,80,50,720,7},
    {"DISH-M03","山药嫩鸡清汤餐","L,D","POULTRY","FAM_CHICKEN_BROTH","WARM_BROTH","NONE",460,310,150,78,90,320,9},
    {"DISH-M04","柠香蒸鳕鱼薯泥餐","L,D","WHITE_FISH","FAM_FISH_LEMON","STEAMED_LIGHT","SEAFOOD",480,310,140,86,45,380,4},
    {"DISH-M05","迷迭香牛肉南瓜餐","L,D","LEAN_BEEF","FAM_BEEF_HERB","ROAST_SAVORY","NONE",480,310,155,79,55,340,7},
    {"DISH-M06","冬瓜火鸡清汤餐","L,D","POULTRY","FAM_TURKEY_SOUP","WARM_BROTH","NONE",460,300,145,76,30,540,9},
    {"DISH-M07","米香蒸比目鱼餐","L,D","WHITE_FISH","FAM_FISH_RICE","STEAMED_LIGHT","SEAFOOD",480,320,150,87,110,360,4},
    {"DISH-M08","黑椒瘦牛肉杂豆饭","L,D","LEAN_BEEF","FAM_BEEF_PEPPER","ROAST_SAVORY","NONE",500,330,155,98,50,200,3},
    {"DISH-M09","小白菜鸭胸清汤餐","L,D","POULTRY","FAM_DUCK_CLEAR","WARM_BROTH","NONE",480,320,150,77,45,420,9},
    {"DISH-M10","莳萝蒸鲷鱼莲藕餐","L,D","WHITE_FISH","FAM_FISH_DILL","STEAMED_LIGHT","SEAFOOD",460,300,145,85,40,200,4},
    {"DISH-M11","甜椒精瘦牛肉荞麦餐","L,D","LEAN_BEEF","FAM_BEEF_GRIDDLE","ROAST_SAVORY","NONE",480,320,150,100,60,580,6},
    {"DISH-M12","萝卜鸡腿清汤餐","L,D","POULTRY","FAM_CHICKEN_RADISH","WARM_BROTH","NONE",470,310,150,78,105,480,10},
    {"DISH-M13","番茄烩豆腐糙米饭","L,D","SOY_EGG","FAM_TOFU_BOWL","STEAMED_LIGHT","NONE",470,325,155,71,20,260,4},
    {"DISH-M14","鹰嘴豆南瓜糙米饭","L,D","WHOLE_GRAIN","FAM_PUMPKIN_GRAIN","ROAST_SAVORY","NONE",500,310,150,61,95,260,5},
    {"DISH-M15","彩椒豆蛋蛋包饭","L,D","SOY_EGG","FAM_EGG_PEPPER","SPICY_TANGY","NONE",490,320,140,64,25,720,5},
    {"DISH-M16","黑米红豆芋头拼盘","L,D","WHOLE_GRAIN","FAM_TARO_GRAIN","KONJAC_FIBER","NONE",500,320,160,72,15,220,3},
    {"DISH-M17","茄汁魔芋豆腐碗","L,D","SOY_EGG","FAM_KONJAC_TOFU","KONJAC_FIBER","NONE",470,300,155,65,30,400,5},
    {"DISH-M18","甜酸杂粮扁豆焗饭","L,D","WHOLE_GRAIN","FAM_LENTIL_GRAIN","WARM_BROTH","NONE",480,325,140,68,45,320,8},
    {"DISH-M19","菌菇滑蛋糙米餐","L,D","LEAFY_MUSHROOM","FAM_EGG_MUSHROOM","SPICY_TANGY","NONE",480,300,155,63,20,340,6},
    {"DISH-M20","鲜菇菜心燕麦饭","L,D","LEAFY_MUSHROOM","FAM_VEG_WARM","KONJAC_FIBER","NONE",500,300,150,63,110,560,8},
    {"DISH-M21","鳕鱼鲜虾藜麦凉拌碗","L,D","WHITE_FISH","FAM_SHRIMP_SEAFOOD","COLD_SALAD","SEAFOOD;RAW_COLD",450,295,145,95,95,600,3},
    {"DISH-M22","老火鸭汤杂粮饭","L,D","POULTRY","FAM_DUCK_BROTH","WARM_BROTH","OLD_BROTH",480,315,150,118,95,360,10},
    {"DISH-M23","浓牛骨汤根茎饭","L,D","LEAN_BEEF","FAM_BEEF_STEW","WARM_BROTH","OLD_BROTH",480,320,155,115,110,680,10},
    {"DISH-M24","乳酪香草牛肉焗饭","L,D","LEAN_BEEF","FAM_BEEF_CHEESE","ROAST_SAVORY","DAIRY",500,340,160,86,90,360,8},
    {"DISH-M25","红椒鸡肉魔芋凉面","L,D","POULTRY","FAM_CHICKEN_KONJAC","COLD_SALAD","RAW_COLD",440,295,135,75,20,520,2},
    {"DISH-M26","油炸鳕鱼杂粮饭","L,D","WHITE_FISH","FAM_FISH_FRIED","ROAST_SAVORY","SEAFOOD;DEEP_FRIED",570,305,190,91,105,400,6},
    {"DISH-M27","酸香小米豆腐饭","L,D","WHOLE_GRAIN","FAM_MILLET_ROAST","SPICY_TANGY","NONE",450,270,170,72,90,380,7},
    {"DISH-M28","花椰菜豆腐羹配薏米","L,D","SOY_EGG","FAM_SOY_BROTH","WARM_BROTH","NONE",420,260,160,66,65,240,7},
    {FIXED,"营养科固定加餐","SNACK","FIXED_PANTRY","FIXED_SNACK","NONE","NONE",150,100,80,15,40,120,5},
};
#define DISH_COUNT ((int)(sizeof dishes / sizeof dishes[0]))
#define SNACK (DISH_COUNT - 1)

typedef struct {
    const char *id, *name, *blocked;
    int kcal_min, kcal_max, protein_min, protein_max, gl_max, purine_max;
    int target_low, target_high, target_protein, target_gl, target_purine;
    int slot_gl_max, rolling_max, threshold;
} Cohort;
static const Cohort cohorts[] = {
    {"GRP-GLU","控糖组","DAIRY",1360,1560,850,1100,545,260,1410,1500,900,530,230,160,0,2445},
    {"GRP-GOUT","痛风组","SEAFOOD;OLD_BROTH",1350,1560,850,1100,560,235,1410,1500,900,535,219,0,440,2360},
    {"GRP-SLIM","减脂组","DEEP_FRIED",1340,1530,850,1100,550,260,1410,1500,900,530,230,0,0,2480},
    {"GRP-PREG","孕产组","RAW_COLD;HIGH_CAFFEINE",1390,1590,870,1130,565,265,1410,1510,910,540,231,0,0,2615},
};
static const char *slots[] = {"B","L","D","SNACK"};
static const char *categories[] = {"WHITE_FISH","LEAN_BEEF","POULTRY"};
static const int quotas[] = {3,3,4};
enum { TOTAL_TARGET = 9980, FLAVOR_PENALTY = 45, SODIUM_PENALTY = 55 };
static const int linear_weights[GROUPS][7] = {
    {247,-2,1,-4,4,1,-14},
    {88,2,-1,1,-2,-4,6},
    {214,-4,3,-1,3,-1,-18},
    {-314,4,3,1,-4,-1,18},
};
static const int n1[] = {49,52,48,50};
static const int n2[] = {41,42,39,44};
static const int n3[] = {31,31,29,32};
static const int n4[] = {27,29,26,28};
static const int n5[] = {42,40,44,38};
static const int kcal_center[] = {1450,1455,1435,1475};
static const char *golden[][2] = {
    {"STEAMED_LIGHT","KONJAC_FIBER"}, {"WARM_BROTH","ROAST_SAVORY"},
    {"ROAST_SAVORY","SPICY_TANGY"}, {"WARM_BROTH","STEAMED_LIGHT"},
};

static int linear_slot(int g, const Dish *d) {
    const int *w=linear_weights[g];
    return w[0] + w[1]*(d->kcal/10) + w[2]*(d->protein/5) + w[3]*(d->gl/5)
        + w[4]*(d->fiber/5) + w[5]*(d->sodium/20) + w[6]*d->warmth;
}

static int animal(const Dish *d) {
    for(int k=0;k<3;k++) if(!strcmp(d->category,categories[k])) return 1;
    return 0;
}

static int plant(const Dish *d) {
    return !strcmp(d->category,"SOY_EGG") || !strcmp(d->category,"WHOLE_GRAIN");
}

static void dish_json(int i) {
    const Dish *d = &dishes[i];
    printf("{\"dish_id\":\"%s\",\"dish_name\":\"%s\",\"allowed_slots\":\"%s\","
           "\"ingredient_category\":\"%s\",\"main_dish_family\":\"%s\",\"flavor_tag\":\"%s\","
           "\"allergen_tags\":\"%s\",\"kcal\":%d,\"protein_x10\":%d,\"gl_x10\":%d,\"purine_mg\":%d,"
           "\"protein_g\":%d.%d,\"gl\":%d.%d,\"fiber_x10\":%d,\"fiber_g\":%d.%d,"
           "\"sodium_mg\":%d,\"warmth_index\":%d,\"is_protected\":%s}",
           d->id,d->name,d->slots,d->category,d->family,d->flavor,d->tags,d->kcal,d->protein,d->gl,d->purine,
           d->protein/10,d->protein%10,d->gl/10,d->gl%10,d->fiber,d->fiber/10,d->fiber%10,
           d->sodium,d->warmth,i==SNACK?"true":"false");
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
               "\"bounds\":{\"kcal_min\":%d,\"kcal_max\":%d,"
               "\"protein_min_x10\":%d,\"protein_max_x10\":%d,\"gl_max_x10\":%d,\"purine_max\":%d},"
               "\"targets\":{\"kcal_low\":%d,\"kcal_high\":%d,\"protein_min_x10\":%d,"
               "\"gl_ideal_x10\":%d,\"purine_ideal\":%d},"
               "\"slot_d_gl_max_x10\":%d,"
               "\"rolling_purine_max\":%d,\"satisfaction_threshold\":%d}",
               g?",":"",c->id,c->name,c->blocked,c->kcal_min,c->kcal_max,c->protein_min,
               c->protein_max,c->gl_max,c->purine_max,c->target_low,c->target_high,c->target_protein,
               c->target_gl,c->target_purine,c->slot_gl_max,c->rolling_max,c->threshold);
    }
    printf("],\"total_satisfaction_threshold\":%d,"
           "\"supply\":{\"scheduled_outages\":[\"LEAFY_MUSHROOM\"],\"phase1_quotas\":{", TOTAL_TARGET);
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

static void phase1_feedback(void) {
    static const char *secondary[] = {"KONJAC_FIBER","WARM_BROTH","SPICY_TANGY","WARM_BROTH"};
    int plan=key(0,"plan"), usage[3]={0};
    const Dish *rejected[GROUPS]={0};
    const char *preferred[GROUPS];
    for(int g=0;g<GROUPS;g++) {
        int group=key(plan,cohorts[g].id), warmth=0, plants=0;
        for(int d=0;d<2;d++) {
            int day=key(group,d?"D2":"D1");
            for(int s=0;s<EDITABLE;s++) {
                int i=find_dish(key(day,slots[s]));
                if(i<0 || i==SNACK || !strchr(dishes[i].slots,slots[s][0])) invalid();
                const Dish *dish=&dishes[i];
                warmth+=dish->warmth;
                for(int k=0;k<3;k++) usage[k]+=!strcmp(dish->category,categories[k]);
                if(s==0) continue;
                plants+=plant(dish);
                if(!rejected[g] || dish->sodium>=rejected[g]->sodium) rejected[g]=dish;
            }
        }
        preferred[g]=warmth>=36?"STEAMED_LIGHT":plants>=2?secondary[g]:g==2?"COLD_SALAD":"ROAST_SAVORY";
    }
    printf("{\"feedback\":{");
    for(int g=0;g<GROUPS;g++)
        printf("%s\"%s\":{\"rejected_dish_id\":\"%s\",\"preferred_boost\":\"%s\"}",
               g?",":"",cohorts[g].id,rejected[g]->id,preferred[g]);
    printf("},\"outage_categories\":[\"LEAFY_MUSHROOM\"");
    for(int k=0;k<3;k++) if(usage[k]>quotas[k]) printf(",\"%s\"",categories[k]);
    puts("]}");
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

typedef struct { int kcal, protein, gl, purine, fiber, sodium, warmth, complete, safe; } Totals;
typedef struct { int filled, score; } Score;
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
        number_is(state,"fiber_x10",fixed->fiber) && number_is(state,"sodium_mg",fixed->sodium) &&
        number_is(state,"warmth_index",fixed->warmth) && key(state,"is_protected")>=0 &&
        tokens[key(state,"is_protected")].kind=='t';
    int protected_count=0, filled=0,total_score=0;
    int chosen[GROUPS][DAYS][SLOTS];
    Totals daily[GROUPS][DAYS]={0};
    Score scores[GROUPS]={0};

    printf("{\"violations\":[");
    for(int g=0;g<GROUPS;g++) {
        const Cohort *c=&cohorts[g];
        Score *score=&scores[g];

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
                t->fiber+=dish->fiber;
                t->sodium+=dish->sodium;
                if(s==3) continue;
                t->warmth+=dish->warmth;
                score->score+=linear_slot(g,dish);
                if(tags_overlap(dish->tags,c->blocked)) violation(ALLERGY,g,d,s,"blocked_tag",1,0);
                if(active && d>=2) {
                    int rejected=equal(key(group_feedback,"rejected_dish_id"),dish->id);
                    if(array_has(outages,dish->category)) violation(OUTAGE,g,d,s,"outage_category",1,0);
                    if(rejected) violation(REJECTION,g,d,s,"rejected_dish",1,0);
                    if(s>0 && !rejected && equal(key(group_feedback,"preferred_boost"),dish->flavor))
                        score->score+=n4[g];
                }
                if(s==2 && c->slot_gl_max)
                    bound(t,g,d,s,"slot_gl_max_x10",dish->gl,c->slot_gl_max,dish->gl>c->slot_gl_max);
                if(s>0) {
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
                const Dish *l=&dishes[lunch], *r=&dishes[dinner];
                if((animal(l) && plant(r)) || (plant(l) && animal(r))) score->score+=n1[g];
                if(!strcmp(l->flavor,r->flavor)) score->score-=FLAVOR_PENALTY;
                if((!strcmp(l->flavor,golden[g][0]) && !strcmp(r->flavor,golden[g][1])) ||
                   (!strcmp(r->flavor,golden[g][0]) && !strcmp(l->flavor,golden[g][1]))) score->score+=n5[g];
            }
            if(d>0 && dinner>=0 && chosen[g][d-1][2]>=0 &&
               !strcmp(dishes[dinner].flavor,dishes[chosen[g][d-1][2]].flavor)) {
                score->score-=30;
            }
            t->complete=present==EDITABLE;
            if(t->complete) {
                int deviation=abs(t->kcal-kcal_center[g])-40;
                if(deviation>0) score->score-=deviation/2;
                bound(t,g,d,-1,"kcal_min",t->kcal,c->kcal_min,t->kcal<c->kcal_min);
                bound(t,g,d,-1,"kcal_max",t->kcal,c->kcal_max,t->kcal>c->kcal_max);
                bound(t,g,d,-1,"protein_min_x10",t->protein,c->protein_min,t->protein<c->protein_min);
                bound(t,g,d,-1,"protein_max_x10",t->protein,c->protein_max,t->protein>c->protein_max);
                bound(t,g,d,-1,"gl_max_x10",t->gl,c->gl_max,t->gl>c->gl_max);
                bound(t,g,d,-1,"purine_max",t->purine,c->purine_max,t->purine>c->purine_max);
                if(t->safe && t->kcal>=c->target_low && t->kcal<=c->target_high &&
                   t->protein>=c->target_protein && t->gl<=c->target_gl && t->purine<=c->target_purine)
                    score->score+=n3[g];
                if(d>0 && daily[g][d-1].complete) {
                    const Totals *prev=&daily[g][d-1];
                    if(abs(t->warmth-prev->warmth)>=6) score->score+=n2[g];
                    if(t->sodium>1400 && prev->sodium>1400) score->score-=SODIUM_PENALTY;
                    int rolling=t->purine+prev->purine;
                    if(c->rolling_max && rolling>c->rolling_max)
                        violation(NUTRITION,g,d,-1,"rolling_purine_max",rolling,c->rolling_max);
                }
            }
        }
        filled+=score->filled;
    }
    for(int g=0;g<GROUPS;g++) {
        for(int d=0;d<DAYS;d++) for(int s=0;s<EDITABLE;s++) {
            int i=chosen[g][d][s], same_category=0, same_flavor=0;
            if(i<0) continue;
            for(int other=0;other<GROUPS;other++) {
                int j=chosen[other][d][s];
                if(j<0) continue;
                same_category+=!strcmp(dishes[i].category,dishes[j].category);
                same_flavor+=!strcmp(dishes[i].flavor,dishes[j].flavor);
            }
            if(same_category>=3) scores[g].score-=s==0?24:34;
            if(s>0 && same_flavor>=3) scores[g].score-=28;
        }
        total_score+=scores[g].score;
    }
    printf("],\"protected_intact\":%s,\"protected_slots_count\":%d,\"filled_editable_slots\":%d,"
           "\"allergy_violations\":%d,\"nutrition_bound_violations\":%d,\"consecutive_repeat_violations\":%d,"
           "\"outage_violations\":%d,\"rejection_violations\":%d,\"total_satisfaction\":%d,\"filled_by_cohort\":{",
           protected_state && protected_count==GROUPS*DAYS?"true":"false",protected_count,filled,
           counts[ALLERGY],counts[NUTRITION],counts[REPEAT],counts[OUTAGE],counts[REJECTION],total_score);
    for(int g=0;g<GROUPS;g++) printf("%s\"%s\":%d",g?",":"",cohorts[g].id,scores[g].filled);
    printf("},\"cohort_satisfaction\":{");
    for(int g=0;g<GROUPS;g++) printf("%s\"%s\":%d",g?",":"",cohorts[g].id,scores[g].score);
    printf("},\"daily_totals\":[");
    for(int g=0;g<GROUPS;g++) for(int d=0;d<DAYS;d++) {
        Totals *t=&daily[g][d];
        printf("%s{\"group_id\":\"%s\",\"day\":\"D%d\",\"kcal\":%d,\"protein_g\":%d.%d,"
               "\"gl\":%d.%d,\"protein_x10\":%d,\"gl_x10\":%d,\"purine_mg\":%d,"
               "\"fiber_x10\":%d,\"sodium_mg\":%d,\"warmth_sum\":%d,\"complete\":%s,\"daily_bounds_intact\":%s}",
               g||d?",":"",cohorts[g].id,d+1,t->kcal,t->protein/10,t->protein%10,t->gl/10,t->gl%10,
               t->protein,t->gl,t->purine,t->fiber,t->sodium,t->warmth,t->complete?"true":"false",t->complete&&t->safe?"true":"false");
    }
    puts("]}");
}

int main(int argc,char **argv) {
    if(argc==2 && !strcmp(argv[1],"--catalog")) {
        catalog_json();
        return 0;
    }
    int feedback_mode=argc==2 && !strcmp(argv[1],"--phase1-feedback");
    if(argc!=1 && !feedback_mode) invalid();
    size_t len=fread(input,1,sizeof input-1,stdin);
    if(ferror(stdin) || len==sizeof input-1 || strlen(input)!=len) invalid();
    parse(0);
    space();
    if(input[pos]) invalid();
    if(feedback_mode) phase1_feedback();
    else evaluate();
    return 0;
}
