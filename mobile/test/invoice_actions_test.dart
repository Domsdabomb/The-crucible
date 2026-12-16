import 'dart:async';

import 'package:crucible/src/api/api_client.dart';
import 'package:crucible/src/screens/invoice_detail_screen.dart';
import 'package:crucible/src/state/session.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

class _FakeApiClient extends ApiClient {
  _FakeApiClient({this.getJson, this.postFuture})
      : super(baseUrl: 'http://test');

  final Map<String, dynamic>? getJson;
  final Completer<Map<String, dynamic>>? postFuture;

  @override
  Future<Map<String, dynamic>> get(String path,
      {Map<String, String>? query}) async {
    return getJson!;
  }

  @override
  Future<Map<String, dynamic>> post(String path,
      {Map<String, dynamic>? body}) {
    return postFuture!.future;
  }
}

Map<String, dynamic> _invoiceJson({required String status}) => {
      'id': 5,
      'job_id': 12,
      'customer_id': 7,
      'customer_name': 'Jane Doe',
      'labour_cents': 10000,
      'parts_cents': 0,
      'gst_cents': 500,
      'pst_cents': 700,
      'subtotal_cents': 11200,
      'coins_applied': 0,
      'discount_cents': 0,
      'amount_due_cents': 11200,
      'status': status,
      'paid_at': status == 'paid' ? '2026-10-01T00:00:00.000Z' : null,
      'notes': null,
      'created_at': '2026-10-01T00:00:00.000Z',
    };

Future<void> _pumpDetail(WidgetTester tester,
    Map<String, dynamic> invoice) async {
  final session = Session(client: _FakeApiClient(getJson: invoice));
  await tester.pumpWidget(MaterialApp(
    home: InvoiceDetailScreen(
      session: session,
      invoiceId: invoice['id'] as int,
    ),
  ));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('unpaid invoice shows mark-paid and SMS buttons', (tester) async {
    await _pumpDetail(tester, _invoiceJson(status: 'unpaid'));
    expect(find.text('Mark as paid'), findsOneWidget);
    expect(find.text('Send invoice SMS'), findsOneWidget);
  });

  testWidgets('paid invoice hides mark-paid and SMS buttons', (tester) async {
    await _pumpDetail(tester, _invoiceJson(status: 'paid'));
    expect(find.text('Mark as paid'), findsNothing);
    expect(find.text('Send invoice SMS'), findsNothing);
  });

  testWidgets('create-invoice dialog stays open while request runs',
      (tester) async {
    final completer = Completer<Map<String, dynamic>>();
    final session = Session(client: _FakeApiClient(postFuture: completer));
    int? result;

    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: Builder(
          builder: (context) => TextButton(
            onPressed: () async {
              result = await showCreateInvoiceDialog(context, session, 42);
            },
            child: const Text('Open'),
          ),
        ),
      ),
    ));

    await tester.tap(find.text('Open'));
    await tester.pumpAndSettle();
    expect(find.text('Invoice for job #42'), findsOneWidget);

    await tester.tap(find.text('Create'));
    await tester.pump();

    // Tap the barrier, tap the disabled Cancel button, and press Back.
    await tester.tapAt(const Offset(5, 5));
    await tester.pump();
    expect(find.text('Invoice for job #42'), findsOneWidget);

    await tester.tap(find.text('Cancel'));
    await tester.pump();
    expect(find.text('Invoice for job #42'), findsOneWidget);

    await tester.binding.handlePopRoute();
    await tester.pump();
    expect(find.text('Invoice for job #42'), findsOneWidget);

    completer.complete({'id': 7});
    await tester.pumpAndSettle();
    expect(find.text('Invoice for job #42'), findsNothing);
    expect(result, 7);
  });
}
