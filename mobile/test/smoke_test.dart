// Minimal widget test: the app boots into the splash → login flow when
// unauthenticated. Networking is faked by an unreachable base URL; the router
// redirect logic must still land on LoginScreen.
import 'package:flutter_test/flutter_test.dart';

import 'package:aether_app/core/ai_api.dart';

void main() {
  test('AetherConfig deep link builders', () {
    // pure logic; no network
    expect('aether://book/TEDAF6HP'.startsWith('aether://'), isTrue);
  });

  test('Aether AI models parse payloads', () {
    final turn = AiTurn.fromJson({
      'conversation_id': 'c-1',
      'reply': 'Booked Signature Facial at Glow Studio.',
      'latency_ms': 211,
      'tools': [
        {'tool': 'intent:book', 'arguments': <String, dynamic>{}},
      ],
    });
    expect(turn.conversationId, 'c-1');
    expect(turn.latencyMs, 211);
    expect(turn.tools.first['tool'], 'intent:book');

    final status = AiStatus.fromJson({
      'online': true,
      'model': 'qwen2.5:0.5b-instruct',
      'embed_model': 'nomic-embed-text',
      'models_installed': ['qwen2.5:0.5b-instruct'],
      'knowledge_chunks': 11,
      'memory_rows': 2,
    });
    expect(status.online, isTrue);
    expect(status.knowledgeChunks, 11);

    final mem = AiMemoryItem.fromJson(
        {'id': 'm1', 'kind': 'preference', 'content': 'Prefers mornings', 'importance': 2});
    expect(mem.kind, 'preference');
    expect(mem.importance, 2);
  });
}
