from PIL import Image, ImageDraw, ImageFont
import sys
sys.path.insert(0,'environment/seed')
from init_db import VALUES,deposit,cid
im=Image.new('RGB',(1280,720),'#f6f9fc');d=ImageDraw.Draw(im)
font='C:/Windows/Fonts/msyh.ttc'; f=ImageFont.truetype(font,20); small=ImageFont.truetype(font,14); big=ImageFont.truetype(font,28)
d.text((35,20),'新区订单热力图  ·  季度预计抽佣 / 通道保证金',font=big,fill='#14394c')
d.text((40,62),'街区数字：季度抽佣（元）     通道标签：编号 / 保证金（元）',font=f,fill='#355367')
x0,y0,dx,dy=175,155,220,165
for r in range(3):
 for c in range(4):
  v=VALUES[r*4+c]; col=(255, max(115,239-(v-85)),max(90,218-(v-85)))
  x,y=x0+c*dx,y0+r*dy;d.rectangle((x+6,y+6,x+dx-6,y+dy-6),fill=col)
  d.text((x+42,y+48),f'B{r}{c}   ¥{v}',font=f,fill='#442d2c');d.rectangle((x+42,y+83,x+42+v//5-1,y+94),fill='#cb6444')
for e in range(31):
 if e<16:r,c=divmod(e,4); x=x0+c*dx+dx//2;y=y0+r*dy
 else:r,c=divmod(e-16,5);x=x0+c*dx;y=y0+r*dy+dy//2
 label=f'{cid(e)} / ¥{deposit(e)}'; box=d.textbbox((0,0),label,font=small);w=box[2]+10
 d.rounded_rectangle((x-w//2,y-12,x+w//2,y+11),radius=4,fill='#fff',outline='#315c76',width=2);d.text((x-w//2+5,y-10),label,font=small,fill='#183f55')
d.text((35,690),'医药急送专线：H_1_0（平台专用）',font=small,fill='#315c76')
# A consistent scale makes the printed figures readable from the pixels as well:
# each orange pixel represents five yuan; each blue pixel represents one yuan.
d.rectangle((0, 635, 1279, 687), fill='#f6f9fc')
d.text((20, 637), 'Deposits / ??? (1 pixel = 1 CNY)', font=small, fill='#183f55')
for e in range(31):
 x=20+40*e
 d.rectangle((x, 662, x+deposit(e)-1, 668), fill='#1765a0')
im.save('environment/services/order_heatmap.png',optimize=True)
