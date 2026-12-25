import {build} from 'vite'
import {readFile,writeFile,mkdir} from 'node:fs/promises'

const bundle=await build({
  base:'./', publicDir:false,
  build:{
    write:false,assetsInlineLimit:Infinity,cssCodeSplit:false,
    rollupOptions:{input:'src/studio/App.tsx',output:{inlineDynamicImports:true,format:'es'}}
  }
})
const js=bundle.output.find(item=>item.type==='chunk' && item.isEntry)
const css=bundle.output.find(item=>item.fileName.endsWith('.css'))
if(!js||!css||bundle.output.length!==2)throw Error('Unexpected offline bundle')
const html=await readFile('index.html','utf8')
const output=html.replace('</head>',()=>'<style>'+css.source+'</style></head>')
  .replace('<script type="module" src="/src/entry.ts"></script>',()=>
    '<script type="module">'+js.code.replace(/<\/script/gi,'<\\/script')+'</script>')
await mkdir('offline',{recursive:true})
await writeFile('offline/ManAI.html',output)
console.log('offline/ManAI.html')
