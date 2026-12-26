// An inline PNG in the offline build can exceed the browser's CSS variable length limit.
// Use one document-scoped blob URL per sheet and keep regular Vite URLs unchanged.
function sheetUrl(source:URL){
  if(source.protocol!=='data:')return source.href
  const payload=source.href.slice(source.href.indexOf(',')+1)
  const bytes=Uint8Array.from(atob(payload),c=>c.charCodeAt(0))
  return URL.createObjectURL(new Blob([bytes],{type:'image/png'}))
}

const film=sheetUrl(new URL('./art/film.png',import.meta.url))
const anime=sheetUrl(new URL('./art/anime.png',import.meta.url))
const cards=sheetUrl(new URL('./art/cards.png',import.meta.url))

// Each original illustration sheet holds six frames, in reading order.
export function artwork(index:number,type:number,tools=false){
  return {url:tools?cards:type?anime:film,column:index%3,row:Math.floor(index/3)}
}
