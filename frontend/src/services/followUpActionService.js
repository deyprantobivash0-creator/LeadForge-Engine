import api from "./api";
/** @typedef {'PREPARED'|'APPROVED'|'REJECTED'|'EXECUTING'|'SUCCEEDED'|'FAILED'} ActionState */
/** @typedef {{id:string,lead_id:number,decision_id:string,action_type:'CREATE_INTERNAL_FOLLOW_UP_TASK',title:string,status:ActionState,revision:number,prepared_at:string,prepared_by:number}} FollowUp */
/** @typedef {{id:string,action_id:string,lead_id:number,title:string,created_at:string,created_by:number}} Task */
/** @typedef {{event_id:string,actor_id:string,authority_role:string,occurred_at:string,transition:ActionState,revision:number}} ActionEvent */
/** @typedef {{action:FollowUp,result:Task|null,history:ActionEvent[]}} ActionDetail */
/** @param {number|string} lead @param {string} decision @param {number} offset @returns {Promise<FollowUp[]>} */
export const listFollowUps = (lead, decision, offset) => api.get(`/api/leads/${lead}/follow-up-actions`, { organization: true, params: { decision_id: decision, limit: 20, offset } });
/** @param {number|string} lead @param {string} action @returns {Promise<ActionDetail>} */
export const getFollowUp = (lead, action) => api.get(`/api/leads/${lead}/follow-up-actions/${action}`, { organization: true });
/** @param {number|string} lead @param {string} decision @returns {Promise<ActionDetail>} */
export const prepareFollowUp = (lead, decision) => api.post(`/api/leads/${lead}/follow-up-actions`, { decision_id: decision }, { organization: true });
/** @param {number|string} lead @param {FollowUp} action @param {'approve'|'reject'|'execute'} command @returns {Promise<ActionDetail>} */
export const commandFollowUp = (lead, action, command) => api.post(`/api/leads/${lead}/follow-up-actions/${action.id}/${command}`, { expected_revision: action.revision }, { organization: true });
