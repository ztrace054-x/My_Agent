import {stripTypeScriptTypes} from 'node:module';
import {readFileSync,writeFileSync,copyFileSync,mkdirSync} from 'node:fs';
mkdirSync('dist',{recursive:true});
for(const name of ['mock','live','app']) writeFileSync('dist/'+name+'.js',stripTypeScriptTypes(readFileSync('src/'+name+'.ts','utf8')).replace(/[ \t]+$/gm,''));
for(const name of ['index.html','style.css'])copyFileSync('src/'+name,'dist/'+name);
