import {stripTypeScriptTypes} from 'node:module';
import {readFileSync,writeFileSync,copyFileSync,mkdirSync} from 'node:fs';
mkdirSync('dist',{recursive:true});
for(const name of ['live','voice','app']) writeFileSync('dist/'+name+'.js',stripTypeScriptTypes(readFileSync('src/'+name+'.ts','utf8')).replace(/[ \t]+$/gm,''));
for(const name of ['index.html','style.css','manrope.woff2.b64','manrope-OFL.txt',
 'hind-siliguri-400.woff2.b64','hind-siliguri-500.woff2.b64','hind-siliguri-600.woff2.b64','hind-siliguri-OFL.txt'])copyFileSync('src/'+name,'dist/'+name);
