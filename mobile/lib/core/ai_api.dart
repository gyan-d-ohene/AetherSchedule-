/// Aether AI — typed access to the platform's own local-model assistant
/// (/api/v1/ai/*). Same JWT session as the rest of the app.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'aether_api.dart';
import 'api_client.dart';

// ------------------------------------------------------------------ models

class AiStatus {
  final bool online;
  final String model;
  final String embedModel;
  final List<String> modelsInstalled;
  final int knowledgeChunks;
  final int memoryRows;

  const AiStatus({
    required this.online,
    required this.model,
    required this.embedModel,
    required this.modelsInstalled,
    required this.knowledgeChunks,
    required this.memoryRows,
  });

  factory AiStatus.fromJson(Map<String, dynamic> json) => AiStatus(
        online: json['online'] == true,
        model: (json['model'] ?? '') as String,
        embedModel: (json['embed_model'] ?? '') as String,
        modelsInstalled: ((json['models_installed'] ?? const []) as List)
            .map((e) => e.toString())
            .toList(),
        knowledgeChunks: (json['knowledge_chunks'] as num?)?.toInt() ?? 0,
        memoryRows: (json['memory_rows'] as num?)?.toInt() ?? 0,
      );
}

class AiTurn {
  final String conversationId;
  final String reply;
  final int latencyMs;
  final List<Map<String, dynamic>> tools;

  const AiTurn({
    required this.conversationId,
    required this.reply,
    required this.latencyMs,
    required this.tools,
  });

  factory AiTurn.fromJson(Map<String, dynamic> json) => AiTurn(
        conversationId: (json['conversation_id'] ?? '') as String,
        reply: (json['reply'] ?? '') as String,
        latencyMs: (json['latency_ms'] as num?)?.toInt() ?? 0,
        tools: ((json['tools'] ?? const []) as List)
            .whereType<Map<String, dynamic>>()
            .toList(),
      );
}

class AiConversationItem {
  final String id;
  final String title;
  final int messageCount;
  final String lastMessageAt;

  const AiConversationItem({
    required this.id,
    required this.title,
    required this.messageCount,
    required this.lastMessageAt,
  });

  factory AiConversationItem.fromJson(Map<String, dynamic> json) =>
      AiConversationItem(
        id: (json['id'] ?? '') as String,
        title: (json['title'] ?? 'New chat') as String,
        messageCount: (json['message_count'] as num?)?.toInt() ?? 0,
        lastMessageAt: (json['last_message_at'] ?? '') as String,
      );
}

class AiThreadMessage {
  final String id;
  final String role;
  final String content;
  final int latencyMs;
  final String createdAt;

  const AiThreadMessage({
    required this.id,
    required this.role,
    required this.content,
    required this.latencyMs,
    required this.createdAt,
  });

  factory AiThreadMessage.fromJson(Map<String, dynamic> json) =>
      AiThreadMessage(
        id: (json['id'] ?? '') as String,
        role: (json['role'] ?? 'user') as String,
        content: (json['content'] ?? '') as String,
        latencyMs: (json['latency_ms'] as num?)?.toInt() ?? 0,
        createdAt: (json['created_at'] ?? '') as String,
      );
}

class AiMemoryItem {
  final String id;
  final String kind;
  final String content;
  final int importance;

  const AiMemoryItem({
    required this.id,
    required this.kind,
    required this.content,
    required this.importance,
  });

  factory AiMemoryItem.fromJson(Map<String, dynamic> json) => AiMemoryItem(
        id: (json['id'] ?? '') as String,
        kind: (json['kind'] ?? 'fact') as String,
        content: (json['content'] ?? '') as String,
        importance: (json['importance'] as num?)?.toInt() ?? 0,
      );
}

// ------------------------------------------------------------------ provider

/// AI endpoints. Mounted in the Riverpod graph next to [aetherApiProvider].
class AetherAiApi {
  final ApiClient client;

  AetherAiApi(this.client);

  Future<AiStatus> status() async {
    final data = await client.get('/ai/status');
    return AiStatus.fromJson(data);
  }

  Future<AiTurn> chat(String message, {String? conversationId}) async {
    final data = await client.post('/ai/chat', body: {
      'message': message,
      'surface': 'app',
      if (conversationId != null && conversationId.isNotEmpty)
        'conversation_id': conversationId,
    });
    return AiTurn.fromJson(data);
  }

  Future<List<AiConversationItem>> conversations() async {
    final data = await client.get('/ai/conversations');
    return ((data['items'] ?? const []) as List)
        .map((e) => AiConversationItem.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<List<AiThreadMessage>> thread(String conversationId) async {
    final data = await client.get('/ai/conversations/$conversationId/messages');
    return ((data['messages'] ?? const []) as List)
        .map((e) => AiThreadMessage.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<void> deleteConversation(String conversationId) =>
      client.delete('/ai/conversations/$conversationId');

  Future<int> deleteAllHistory() async {
    final data = await client.delete('/ai/history');
    return (data['conversations_removed'] as num?)?.toInt() ?? 0;
  }

  Future<List<AiMemoryItem>> memories() async {
    final data = await client.get('/ai/memories');
    return ((data['items'] ?? const []) as List)
        .map((e) => AiMemoryItem.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<void> forgetMemory(String id) => client.delete('/ai/memories/$id');

  Future<void> forgetAllMemories() =>
      client.post('/ai/memories/forget-all', body: {});
}

final aetherAiApiProvider = Provider<AetherAiApi>((ref) {
  final api = ref.watch(aetherApiProvider);
  return AetherAiApi(api.client);
});
