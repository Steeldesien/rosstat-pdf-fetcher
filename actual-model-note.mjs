import {reportReceiptKey} from './report-files.mjs';
import {scheduledRelease} from './scheduled-delivery.mjs';

const storageKey = day => 'actual-model-note:'+day;
const validDay = day => /^\d{4}-\d{2}-\d{2}$/.test(day);
const targetKey = target => `${target.chatId}:${target.threadId||0}`;
const telegramKey = (day,target) => `actual-model-note-telegram:${day}:${targetKey(target)}`;
const releaseDay = job => scheduledRelease(job) ? job.targetId.split(':')[1] : '';

export class ActualModelNote {
  constructor(store) { this.store=store; }

  async status(day) {
    if (!validDay(day)) throw Error('Invalid release day');
    const note=await this.store.get(storageKey(day));
    if (!note) return null;
    const telegram=await Promise.all(note.targets.map(async target=>
      (await this.store.get(telegramKey(day,target)))?.status||'pending'));
    const email=(await this.store.get('actual-model-note-email:'+day))?.status||'pending';
    const status=telegram.every(item=>item==='sent')&&email==='accepted'?'sent':'pending';
    return {day,status,sha256:note.sha256,telegram,email};
  }

  async queue(day,destinations,file) {
    const {name,bytes}=file;
    if (!validDay(day) || destinations.length!==2 || !destinations.every(d=>/^-\d+$/.test(d.chatId))
        || typeof name!=='string' || name.length>180 || /[\\/\x00-\x1f]/.test(name) || !name.endsWith('.pdf')
        || !(bytes instanceof Uint8Array) || bytes.length>120000
        || new TextDecoder().decode(bytes.slice(0,5))!=='%PDF-') throw Error('Invalid actual report note');
    const key=storageKey(day);
    const existing=await this.store.get(key);
    const digest=await crypto.subtle.digest('SHA-256',bytes);
    const sha256=Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,'0')).join('');
    if (existing) {
      if(existing.sha256!==sha256)throw Error('Different note already scheduled for this release');
      return this.status(day);
    }
    await this.store.put(key,{sha256,name,bytes,targets:destinations.map(({chatId,threadId})=>({chatId,threadId:threadId||0}))});
    return this.status(day);
  }

  async forEmail(job) {
    const day=releaseDay(job);
    if(!validDay(day))return null;
    const note=await this.store.get(storageKey(day));
    if(!note || await this.store.get('actual-model-note-email:'+day))return null;
    return {name:note.name,content:btoa(Array.from(note.bytes,byte=>String.fromCharCode(byte)).join(''))};
  }

  async recordEmail(job,status) {
    const day=releaseDay(job);
    if(validDay(day)&&await this.store.get(storageKey(day)))await this.store.put('actual-model-note-email:'+day,{status});
  }

  async send(job,key,destination,kinds,send) {
    if (!destination) return;
    const day=releaseDay(job);
    if (!validDay(day)) return;
    const note=await this.store.get(storageKey(day));
    if (!note?.targets.some(target=>targetKey(target)===targetKey(destination)))return;
    const receipt=telegramKey(day,destination);
    if(await this.store.get(receipt))return;
    const receipts=await Promise.all(kinds.map(kind=>
      this.store.get(reportReceiptKey(job.id,key,kind,destination))));
    if (!receipts.every(receipt=>receipt?.status==='sent')) return;
    await this.store.put(receipt,{status:'sending'});
    try {
      await send(destination,{name:note.name,bytes:note.bytes});
    } catch {
      await this.store.put(receipt,{status:'uncertain'});
      return;
    }
    await this.store.put(receipt,{status:'sent'});
  }
}
