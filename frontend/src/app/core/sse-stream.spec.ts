import { StreamFrame, isFinishFrame, readSseStream } from './sse-stream';

function responseFrom(chunks: string[]): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
  return new Response(stream);
}

describe('readSseStream', () => {
  it('dispatches every data line, across chunk boundaries, and skips [DONE]', async () => {
    const frames: StreamFrame[] = [];
    const end = await readSseStream(
      responseFrom([
        'data: {"choices":[{"delta":{"content":"Hel',
        'lo"}}]}\n\ndata: {"sent_con',
        'tent": "[PERSON_1]"}\ndata: {"flag": {"category": "personal_data", "message_seq": 2}}\n',
        'data: {"citations": []}\ndata: [DONE]\n',
      ]),
      (frame) => frames.push(frame)
    );
    expect(frames.map((f) => Object.keys(f)[0])).toEqual([
      'choices',
      'sent_content',
      'flag',
      'citations',
    ]);
    expect(frames[0].choices?.[0].delta?.content).toBe('Hello');
    expect(frames[2].flag?.message_seq).toBe(2);
    expect(end.doneMarker).toBeTrue();
  });

  it('reports a body that ended without the [DONE] line', async () => {
    const end = await readSseStream(responseFrom(['data: {"choices":[{"delta":{"content":"Hel"}}]}\n']), () => undefined);
    expect(end.doneMarker).toBeFalse();
  });

  it('recognizes the frame that ends the answer', () => {
    expect(isFinishFrame({ choices: [{ delta: {}, finish_reason: 'stop' }] })).toBeTrue();
    expect(isFinishFrame({ choices: [{ delta: { content: 'x' }, finish_reason: null }] })).toBeFalse();
    expect(isFinishFrame({ citations: [] })).toBeFalse();
  });

  it('skips a malformed line without stopping the stream', async () => {
    const consoleError = spyOn(console, 'error');
    const frames: StreamFrame[] = [];
    await readSseStream(
      responseFrom(['data: not json\ndata: {"error": {"message": "x", "type": "stream_error"}}\n']),
      (frame) => frames.push(frame)
    );
    expect(frames.length).toBe(1);
    expect(frames[0].error?.type).toBe('stream_error');
    expect(consoleError).toHaveBeenCalled();
  });
});
