import 'package:flutter/material.dart';
import '../models/erp_models.dart';
import '../services/auth_service.dart';
import '../services/erp_notice_service.dart';

class ErpNoticesScreen extends StatefulWidget {
  final AuthService? authService;
  final ErpNoticeService? noticeService;

  const ErpNoticesScreen({
    super.key,
    this.authService,
    this.noticeService,
  });

  @override
  State<ErpNoticesScreen> createState() => _ErpNoticesScreenState();
}

class _ErpNoticesScreenState extends State<ErpNoticesScreen> {
  static const List<String> _categories = ['ALL', 'GENERAL', 'EXAMINATION', 'HOLIDAY', 'FEE'];

  late final AuthService _authService;
  late final ErpNoticeService _noticeService;

  String _selectedCategory = 'ALL';
  bool _loading = true;
  String? _errorMsg;
  List<ErpNotice> _notices = [];

  @override
  void initState() {
    super.initState();
    _authService = widget.authService ?? AuthService();
    _noticeService = widget.noticeService ?? ErpNoticeService(authService: _authService);
    _loadNotices();
  }

  Future<void> _loadNotices() async {
    setState(() {
      _loading = true;
      _errorMsg = null;
    });
    final res = await _noticeService.listPublishedNotices(category: _selectedCategory);
    if (!mounted) return;
    setState(() {
      _loading = false;
      if (res.ok && res.data != null) {
        _notices = res.data!;
      } else {
        _notices = [];
        _errorMsg = res.errorMessage ?? 'Unable to load school notices.';
      }
    });
  }

  void _showNoticeDetail(ErpNotice n) {
    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(n.title),
        content: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              Text('${n.category} · ${n.audienceScope}',
                  style: TextStyle(fontSize: 12, color: Colors.indigo.shade700, fontWeight: FontWeight.w600)),
              if (n.className != null && n.className!.isNotEmpty) ...[
                const SizedBox(height: 4),
                Text('Class: ${n.className}${n.sectionName != null ? " ${n.sectionName}" : ""}',
                    style: const TextStyle(fontSize: 12, color: Colors.grey)),
              ],
              if (n.publishedAt != null && n.publishedAt!.isNotEmpty) ...[
                const SizedBox(height: 4),
                Text('Published: ${n.publishedAt}', style: const TextStyle(fontSize: 11, color: Colors.grey)),
              ],
              const Divider(height: 16),
              Text(n.body, style: const TextStyle(fontSize: 14)),
            ],
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Close')),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('School Notices'),
        actions: [
          IconButton(icon: const Icon(Icons.refresh), onPressed: _loading ? null : _loadNotices),
        ],
      ),
      body: Column(
        children: [
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            child: Row(
              children: _categories.map((cat) {
                return Padding(
                  padding: const EdgeInsets.only(right: 6),
                  child: ChoiceChip(
                    label: Text(cat),
                    selected: _selectedCategory == cat,
                    onSelected: (sel) {
                      if (sel && _selectedCategory != cat) {
                        setState(() => _selectedCategory = cat);
                        _loadNotices();
                      }
                    },
                  ),
                );
              }).toList(),
            ),
          ),
          Expanded(
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : _errorMsg != null
                    ? Center(
                        child: Padding(
                          padding: const EdgeInsets.all(16),
                          child: Text(_errorMsg!, style: const TextStyle(color: Colors.red)),
                        ),
                      )
                    : _notices.isEmpty
                        ? const Center(child: Text('No published school notices available.'))
                        : ListView.builder(
                            padding: const EdgeInsets.all(12),
                            itemCount: _notices.length,
                            itemBuilder: (ctx, i) {
                              final n = _notices[i];
                              return Card(
                                margin: const EdgeInsets.only(bottom: 10),
                                child: ListTile(
                                  title: Text(n.title, style: const TextStyle(fontWeight: FontWeight.bold)),
                                  subtitle: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      const SizedBox(height: 4),
                                      Text(n.body, maxLines: 2, overflow: TextOverflow.ellipsis),
                                      const SizedBox(height: 6),
                                      Text(
                                        '${n.category} · ${n.audienceScope}${n.publishedAt != null ? " · ${n.publishedAt}" : ""}',
                                        style: TextStyle(fontSize: 11, color: Colors.grey.shade600),
                                      ),
                                    ],
                                  ),
                                  onTap: () => _showNoticeDetail(n),
                                ),
                              );
                            },
                          ),
          ),
        ],
      ),
    );
  }
}
