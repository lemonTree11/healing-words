# 03 canvas 存图与断行算法

这一篇讲整个项目里技术含量最高的一块：**把一句话画成一张 900×1200 的图片，而且断行不能难看。**

分三部分：
1. canvas 存图的基本流程和三个坑
2. 断行算法（这部分是真算法，能直接搬去别的项目）
3. 内存和格式的取舍

## 一、为什么是 canvas，不是截图

需求是"用户点一下，得到一张能发朋友圈的竖图"。

有两条路：
- **html2canvas**：把 DOM 截成图。优点是所见即所得，缺点是要额外引一个 200KB 的库，而且它对字体、渐变的还原经常有 bug。
- **真 canvas 画一遍**：自己用 `ctx.fillText` 把内容画上去。

这个项目选了后者。理由：内容很简单（底色、虚线框、一个太阳、几行字、一条短线），自己画完全够，而且**字体控制是精确的**——html2canvas 经常因为跨域字体拿不到而退成默认字体。

代价是：**页面上的样式和 canvas 里的样式是两套代码**。改一下卡片边框，两边都得改。这是它唯一的缺点，但要接受它。

## 二、三个坑

### 坑一：canvas 不会等你字体加载完

这是本节最重要的一个。

页面上的字用手写体显示，是因为 CSS 已经生效、浏览器已经把字体下载好了。但 **canvas 是另一套绘制系统**，它调 `ctx.font = '62px "Ma Shan Zheng"'` 时，如果这个字体还没下载完，它会**静默地换成 fallback 字体**（这里是 serif），然后继续画。

不报错，不警告。你看到的是漂亮的手绘卡片，存下来是一张宋体字。

正确做法：

```js
await document.fonts.load(startSize + 'px "Ma Shan Zheng"', text);
await document.fonts.load('30px "Ma Shan Zheng"', text);
```

`document.fonts.load(字体描述, 文字)` 会返回一个 Promise，等到这些文字用到的字体**分片**都下载完才 resolve。

第二个参数必须传具体文字，不能省略。原因：中文字体是切成几十个分片的（按 `unicode-range` 拆分），每个分片只含一部分汉字。浏览器一开始根本不知道你要哪些字，也就不知道要下哪几片。你把文字传进去，它才能算出需要哪些分片。

> 这也是为什么中文字体用 canvas 特别容易翻车：英文字体就一个文件，下完就完了；中文字体要按你要用的字去挑分片下。少传这个参数，几乎必然退成 fallback。

外面包 try/catch 是必须的：

```js
try {
  await document.fonts.load(...);
} catch (e) {}
```

字体服务挂了不该让存图彻底失败。退成宋体总比"点了没反应"好。

### 坑二：`toBlob` 和 `toDataURL` 的取舍

```js
canvas.toDataURL('image/png')   // 返回 base64 字符串，同步，大
canvas.toBlob(cb, 'image/png')  // 返回 Blob，异步，小
```

`toDataURL` 是同步的，会阻塞主线程，而且 base64 会让体积膨胀约 33%。一张 900×1200 的 PNG，Blob 可能 200KB，dataURL 就 270KB。

这个项目用的是 `toBlob`：

```js
const blob = await new Promise(r => canvas.toBlob(r, 'image/png'));
const url = URL.createObjectURL(blob);
```

因为最终要交给用户下载（`<a download>`）或者 `<img src>` 显示，Blob URL 都够用，而且省内存。

### 坑三：`URL.revokeObjectURL` 不调就是内存泄漏

```js
const url = URL.createObjectURL(blob);
img.src = url;
// ...用完
URL.revokeObjectURL(url);   // ← 必须调
```

`createObjectURL` 会在内存里保留这个 Blob，直到页面关闭或者你显式 revoke。用户如果反复点"存图"二十次，就是二十个 200KB 的 Blob 挂在内存里（约 4MB）。

手机上这个量不致命，但会有一种"用久了变卡"的体感。**每一次 create 都要有一次 revoke，这是硬规定。**

这个页面在重新生成图之前会先 revoke 上一张，这就是正确的做法。

## 三、断行算法：核心部分

这部分是本文的重点。**一段中文要画在固定宽度的画布上，怎么断行才不难看？**

### 朴素做法为什么不行

```js
// 最朴素：按宽度贪心
for (const ch of text) {
  if (ctx.measureText(cur + ch).width > maxW) { lines.push(cur); cur = ch; }
  else cur += ch;
}
```

这个一定能放进画布，但会出现**孤字行**——最后一行只剩一两个字。

比如"你不是不够好，只是今天真的太累了。"

按宽度贪心可能断成：

```
你不是不够好，只是今天
真的太累了。          ← 只有 6 个字，但看起来像"尾巴"
```

更糟的情况是最后只剩"了。"两个字。视觉上非常难看，像排版错误。

### 实际的三层策略

代码在 `splitSegs` / `wrapSegs` / `layoutText` 三个函数里。

#### 第一层：先按标点切段

```js
function splitSegs(text){
  const marks = '，。！？；：、…';
  const segs = [];
  let buf = '';
  for (const ch of text){
    buf += ch;
    if (marks.indexOf(ch) >= 0){ segs.push(buf); buf = ''; }
  }
  if (buf) segs.push(buf);
  return segs;
}
```

把句子切成"标点结尾的小段"。中文排版里，**标点后面换行是"天然"的**，读者不会觉得突兀。而在一句话中间硬断（比如"你今天真的很/累了"）就会很别扭。

所以第一原则：**能按标点断，就不要按字断。**

#### 第二层：按段填行，段太长就均分

```js
function wrapSegs(ctx, segs, maxW){
  segs.forEach(function (seg){
    if (ctx.measureText(cur + seg).width <= maxW) { cur += seg; return; }
    if (cur) { lines.push(cur); cur = ''; }
    if (ctx.measureText(seg).width <= maxW) { cur = seg; return; }
    // ...这一段太长了，需要拆
  });
}
```

到这里是普通的按段贪心。关键在于"一段自己就超宽了"怎么办。

直接按字贪心会留短尾。所以这里先试**均分**：

```js
const chars = Array.from(seg);
const need  = Math.max(1, Math.ceil(ctx.measureText(seg).width / maxW));
const per   = Math.ceil(chars.length / need);
```

- `need`：这段文字总共需要几行（总宽 ÷ 每行宽，向上取整）
- `per`：平均每行放几个字（字数 ÷ 行数）

然后按 `per` 切块，检查三个条件：

```js
if (fits && chunks.length === need && chunks[chunks.length-1].length >= 3){
  // 采纳均分结果
}
```

1. **fits**：每块都没超宽（留了 0.5px 测量误差余量）
2. **chunks.length === need**：切出来的行数和预估一致（不一致说明切法不对）
3. **最后一块 ≥ 3 字**：不能有孤字行

三个都满足才用均分。否则退回**逐字贪心**——一定不会超宽，但可能留短尾。

> 为什么不用"均分优先"？因为均分只是"看起来更整齐"，但它可能把一句话从中间硬切开，读起来反而更别扭。所以它的地位是"比贪心好就用它"，不是"永远用它"。

#### 第三层：调字号，直到没有孤行

```js
function layoutText(ctx, text, maxW, startSize){
  const segs = splitSegs(text);
  let chosen = null;
  for (let size = startSize; size >= 44; size -= 2){
    ctx.font = size + 'px "Ma Shan Zheng","Kaiti SC","STKaiti",serif';
    const lines = wrapSegs(ctx, segs, maxW);
    chosen = { size, lines };
    const noOrphan = lines.every(l => l.length >= 3);
    if (noOrphan && lines.length <= 4) break;
  }
  return chosen;
}
```

从大字往小字试，每次减 2px，第一次满足条件就停：

- **没有孤行**（每行 ≥ 3 字）
- **行数不超过 4 行**

字小了，一行能放的字多了，孤行自然就消失了。这是"用字号来解排版问题"，比死磕断行算法简单得多。

两个实现细节：

**`chosen` 每轮都覆盖。** 所以就算一路试到 44px 都不满足，返回的也是最小字号那一版。有结果总比没结果好——宁可挤一点，也不能画不出来。

**每次换字号必须重设 `ctx.font`。**

```js
ctx.font = size + 'px "Ma Shan Zheng"';
```

忘了这行，`measureText` 量的就是上一个字号的宽度，整个断行会整体跑偏。这是 canvas 里非常容易犯的错：`ctx.font` 是状态，不是参数。

### 这个算法的来历

代码注释里写了：

> 这套规则是两次返工换来的：第一版按标点贪心，出现"性，"单独成行；第二版收紧成每行至少 3 字，又出现"道理。"这种两字尾行。现在是"标点优先 + 均分兜底 + 字号自适应"，30 句都验过。

注意最后那句：**30 句都验过**。

这是这段代码能用的真正原因。算法本身不复杂，但它对 30 条真实文案都跑过、都确认没有孤行。**排版的正确性只能靠真实的样本集来保证，不能靠推理。**

这也是可以借鉴的工作方法：写完一段"启发式"代码，一定要拿真实数据全跑一遍，把不满足的挑出来看。光靠想，一定会漏。

## 四、纸纹为什么要在 canvas 里重画一遍

```js
for (let i = 0; i < 1500; i++) {
  // 随机位置撒 1px 半透明小点
}
```

页面上的纸纹是 CSS gradient 平铺的。canvas 里没有这个概念，只能自己撒点。

1500 个点是调出来的：太少显得脏（点稀疏但明显），太多就变成噪点。而且必须**随机**——如果按网格排列，眼睛立刻能看出规律，纸感就没了。

这也是"页面和 canvas 是两套代码"的具体代价：同样的视觉效果，写了两遍。

## 五、尺寸为什么是 900×1200

3:4 的比例。三个理由：

- 微信朋友圈、小红书、Instagram 都吃 3:4 或 4:5，竖图比横图更容易占满屏幕
- 900×1200 在手机上显示清晰（2 倍屏也就 450pt 宽），又不至于太大
- 300 万像素以内的图，微信不会压缩得太狠

如果再大（比如 1200×1600），文件会到 500KB+，发微信会明显变慢，而肉眼几乎看不出区别。

## 可以自己动手验证的地方

1. 把 `document.fonts.load` 那两行注释掉，重新存图。你会拿到一张宋体字的卡片——这就是"静默 fallback"的现场。
2. 在控制台里试这个：

```js
const c = document.createElement('canvas');
const x = c.getContext('2d');
x.font = '60px "Ma Shan Zheng"';
console.log(x.measureText('你今天真的很累了').width);
x.font = '30px "Ma Shan Zheng"';
console.log(x.measureText('你今天真的很累了').width);
```

第二行宽度应该正好是第一行的一半。如果不是，说明字体没加载（`measureText` 用的是 fallback 的度量）。

3. 打开 `layoutText`，把 `lines.length <= 4` 改成 `lines.length <= 1`，看字号会一路降到多小。这能让你体会"约束之间是会打架的"。

## 一句话总结

canvas 存图的技术难点不在"怎么画"，在**三个静默失败**：字体没加载就画（不报错）、`ctx.font` 忘了设（量错宽度）、Blob 忘了 revoke（慢慢吃内存）。而排版算法的价值不在玄妙，在于**它被 30 条真实文案验证过**——这才是它敢用的理由。