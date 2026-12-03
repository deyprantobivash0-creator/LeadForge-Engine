import api from "./api";
/** @typedef {{id:string,address:string,ready:boolean,synthetic:boolean,version:number}} Sender */
/** @typedef {{id:string,decision_id:string,status:string,version:number,snapshot_sha256:string,prepared_by:number,approved_at:string|null,snapshot:{subject:string,body:string,sender:string,recipient:string}}} Message */
/** @typedef {Pick<Message,'id'|'decision_id'|'status'|'version'|'snapshot_sha256'> & {created_at?:string}} Summary */
/** @typedef {Pick<Message,'id'|'version'|'snapshot_sha256'>} CommandTarget */
/** @typedef {{message:Message,attempt:{id:string,result:string}|null,history:{event_id:string,actor_id:string,details:{transition:string},occurred_at:string}[],events:{id:string,kind:string,simulation:boolean}[],eligibility:{result:string,reasons:string[],organization_remaining:number,sender_remaining:number,disabled:boolean}}} Detail */
/** @param {number|string} lead */
const path = lead => `/api/leads/${lead}/outreach-messages`;
/** @returns {Promise<Sender[]>} */
export const senders = () => api.get('/api/outreach/sender-identities', {organization:true});
/** @param {number|string} lead @returns {Promise<Summary[]>} */
export const list = lead => api.get(path(lead), {organization:true});
/** @param {number|string} lead @param {string} id @returns {Promise<Detail>} */
export const detail = (lead,id) => api.get(`${path(lead)}/${id}`, {organization:true});
/** @param {number|string} lead @param {{decision_id:string,sender_identity_id:string,subject:string,plain_text_body:string,preparation_key:string,replaces_message_id?:string}} payload @returns {Promise<Detail>} */
export const prepare = (lead,payload) => api.post(path(lead),payload,{organization:true});
/** @param {number|string} lead @param {CommandTarget} message @param {string} command @returns {Promise<Detail>} */
export const command = (lead,message,command) => api.post(`${path(lead)}/${message.id}/${command}`, {expected_version:message.version,snapshot_sha256:message.snapshot_sha256,...(command==='authorize-send'?{idempotency_key:crypto.randomUUID()}:{})},{organization:true});
/** @param {number|string} lead @param {boolean} disabled */
export const control = (lead,disabled) => api.post(`/api/leads/${lead}/outreach-controls`,{disabled},{organization:true});
