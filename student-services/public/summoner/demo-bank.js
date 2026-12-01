'use strict';
// Original, synthetic arithmetic only. Local pack answers are intentionally client-side.
window.SUMMONER_BANKS=[{id:'rc-arithmetic',name:'演示 · 方格灯阵',note:'本机生成的原创算术',questions:Array.from({length:18},(_,i)=>{
 const n=2+(i%6), stride=1+Math.floor(i/6), answer=(i*3)%4, value=n*stride+2;
 const options=Array.from({length:4},(_,k)=>String(value+((k-answer+4)%4)));
 return {id:'sq-demo-'+(i+1),kp:'分组计数',diff:1,stem:`灯阵有 ${n} 排，每排点亮 ${stride} 格，边上另有 2 格亮着。共几格亮着？`,options,answer,explain:`${n} × ${stride} + 2 = ${value}`,images:[]};})}];
