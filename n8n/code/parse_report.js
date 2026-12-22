// Validate Claude's response shape and hand the report to the callback. Anything unexpected
// throws, which routes to the failure branch with a clear message.
const response = $input.first().json;
const prepared = $('Build Claude request').first().json;
const request = $('Webhook').first().json.body;

if (response.stop_reason !== 'end_turn') {
  const detail = response.stop_details ? ` (${JSON.stringify(response.stop_details)})` : '';
  throw new Error(`Claude did not finish the report: stop_reason=${response.stop_reason}${detail}`);
}
const text = (response.content || []).find((block) => block.type === 'text')?.text;
if (!text) throw new Error('Claude response contained no text block');

return [{
  json: {
    analysis_id: request.analysis_id,
    status: 'completed',
    execution_id: $execution.id,
    model: response.model,
    report: JSON.parse(text),
    sources: prepared.sources,
    research_notes: prepared.research_notes,
  },
}];
