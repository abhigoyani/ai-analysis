// Turn any error from research, the LLM call or parsing into a "failed" callback.
const STAGES = {
  'Discover pages': 'research',
  'Extract text': 'research',
  'Build Claude request': 'research',
  'Call Claude': 'llm',
  'Parse report': 'llm_output',
};
const request = $('Webhook').first().json.body;
// Error items carry either a string or an { message, description } object, depending on the node.
const raw = $input.first().json.error ?? $input.first().json;
const message = typeof raw === 'string'
  ? raw
  : [raw.message, raw.description].filter(Boolean).join(': ') || JSON.stringify(raw);

return [{
  json: {
    analysis_id: request.analysis_id,
    status: 'failed',
    execution_id: $execution.id,
    error: { stage: STAGES[$prevNode.name] || 'workflow', message: message.slice(0, 1000) },
  },
}];
