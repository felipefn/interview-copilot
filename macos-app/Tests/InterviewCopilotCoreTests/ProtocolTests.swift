import Foundation
import Testing
@testable import InterviewCopilotCore

@Test func decodesFragmentedUTF8AndMultipleEvents() throws {
    let line = #"{"version":1,"type":"transcription.partial","session_id":"s","seq":1,"segment_id":"9","payload":{"text":"Café 🎧","timestamp_ms":50,"final":false}}"#
    let ready = #"{"version":1,"type":"session.ready","session_id":"s","seq":2,"payload":{}}"#
    let bytes = Data((line + "\n" + ready + "\r\n").utf8)
    let split = try #require(bytes.firstIndex(of: 0xC3)) + 1
    var decoder = BackendEventDecoder()
    var events = [BackendEvent]()
    try decoder.receive(bytes.prefix(split)) { events.append($0) }
    #expect(events.isEmpty)
    try decoder.receive(bytes.suffix(from: split)) { events.append($0) }
    try decoder.finish()
    #expect(events.map(\.seq) == [1, 2])
    #expect(events.first?.segmentId == "9")
    guard case .partial(let value) = events.first?.payload else {
        Issue.record("Expected a transcript revision")
        return
    }
    #expect(value.text == "Café 🎧")
    #expect(value.timestampMs == 50)
}

@Test func validatesProtocolAndFraming() throws {
    var decoder = BackendEventDecoder()
    #expect(throws: BackendProtocolError.unsupportedVersion(2)) {
        try decoder.receive(Data("{\"version\":2}\n".utf8)) { _ in }
    }
    #expect(throws: BackendProtocolError.invalidEvent) {
        try decoder.receive(Data("not JSON\n".utf8)) { _ in }
    }
    try decoder.receive(Data("{\"version\":1".utf8)) { _ in }
    #expect(throws: BackendProtocolError.truncatedLine) { try decoder.finish() }
    var small = BackendEventDecoder(maxBytes: 4)
    #expect(throws: BackendProtocolError.oversizedLine) {
        try small.receive(Data("12345".utf8)) { _ in }
    }
}

@Test func commandMatchesPythonSchema() throws {
    let data = try BackendCommand(.request, requestId: "r1").line()
    #expect(data.last == 10)
    let fields = try #require(try JSONSerialization.jsonObject(with: data) as? [String: AnyHashable])
    #expect(fields == ["version": 1, "type": "answer.request", "request_id": "r1"])
}

@Test func oldAndNewRetrievalMetadataRemainCompatible() throws {
    let payload = #""strategy":"bm25","fallback":false,"chunks_retrieved":1,"chunks_used":1,"professional_records_retrieved":0,"professional_records_used":0"#
    let prefix = #"{"version":1,"type":"retrieval.completed","session_id":"s","seq":4,"generation_id":"g1","payload":{"#
    let source = #","sources":[{"chunk_id":"chunk","title":"Git","section":"Rebase","category":"shared","used":true}]"#
    var decoder = BackendEventDecoder()
    var events = [BackendEvent]()
    try decoder.receive(Data((prefix + payload + "}}\n" + prefix + payload + source + "}}\n").utf8)) { events.append($0) }
    let results = events.compactMap { event -> BackendEvent.Retrieval? in
        if case .retrieval(let result) = event.payload { return result }
        return nil
    }
    #expect(results.count == 2)
    #expect(results.first?.sources == nil)
    #expect(results.last?.sources?.first?.title == "Git")
    let instrument = JSONEncoder()
    instrument.keyEncodingStrategy = .convertToSnakeCase
    var roundTrip = try instrument.encode(try #require(events.last))
    roundTrip.append(10)
    try decoder.receive(roundTrip) { #expect($0.generationId == "g1") }
}

@Test @MainActor func decodesAudioCatalogWithHelperProcessAndRejectsDuplicateSources() throws {
    let row = #"{"id":"app:org.example.browser","name":"Browser","bundle_id":"org.example.browser","processes":[{"pid":64,"audio_object_id":80,"name":"Browser Helper","bundle_id":"org.example.browser.helper","is_running_output":true}]}"#
    let sources = try AudioSourceCatalog.decode(Data("[\(row)]".utf8))
    #expect(sources.first?.processes?.first?.audioObjectId == 80)
    #expect(sources.first?.processes?.first?.isRunningOutput == true)
    #expect(throws: AudioDiscoveryError.self) {
        try AudioSourceCatalog.decode(Data("[\(row),\(row)]".utf8))
    }
}

@Test(arguments: SessionConfiguration.InterviewType.allCases)
func decodesInterviewTypeIndependentlyOfKnowledgeProfile(_ type: SessionConfiguration.InterviewType) throws {
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let report = """
        {"version":1,"type":"session.started","session_id":"fixture","seq":1,"payload":{
        "profile":"mobile","model":"fixture","strategy":"bm25","auto_question":false,"interview_type":"\(type.rawValue)"}}
        """
    let event = try decoder.decode(BackendEvent.self, from: Data(report.utf8))
    guard case .started(let session) = event.payload else { Issue.record("Expected session.started"); return }
    #expect(session.interviewType == type && session.profile == "mobile")
    let generation = """
        {"profile":"ai","model":"fixture","style":"natural","english_level":"B1","technical_depth":"advanced"}
        """
    #expect(try decoder.decode(GenerationConfiguration.self, from: Data(generation.utf8)).interviewType == nil)
}

@Test func decodesOptionalOpenAIUsageInJSONLines() throws {
    var decoder = BackendEventDecoder()
    let metrics = """
        {"version":1,"type":"answer.metrics","session_id":"s","seq":1,"generation_id":"g1","payload":{"first_visible_ms":42,"generation_ms":130,"end_to_end_ms":135,"cloud":{"input_tokens":1000,"output_tokens":120,"reasoning_tokens":17,"estimated_cost_usd":0.001,"session_estimated_cost_usd":0.002,"calls":3,"call_limit":5,"priced_calls":2}}}
        """
    var usage: BackendEvent.CloudMetrics?
    try decoder.receive(Data((metrics + "\n").utf8)) { event in
        if case .metrics(let timing) = event.payload {
            #expect(timing.firstVisibleMs == 42)
            #expect(timing.generationMs == 130)
            usage = timing.cloud
        }
    }
    #expect(usage?.inputTokens == 1000)
    #expect(usage?.outputTokens == 120)
    #expect(usage?.reasoningTokens == 17)
    #expect(usage?.estimatedCostUsd == 0.001)
    #expect(usage?.sessionEstimatedCostUsd == 0.002)
    #expect(usage?.calls == 3)
    #expect(usage?.pricedCalls == 2)
}
