import Foundation
import Testing
@testable import ModelData

@Suite struct S3SignerTests {
    static let id = "AKIDEXAMPLE", secret = "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY"

    /// Generic SigV4 (no content-hash header), AWS test-suite "get-vanilla" inputs; expected
    /// value from botocore's SigV4Auth.
    @Test func matchesBotocoreGenericSigV4() throws {
        var r = URLRequest(url: URL(string: "https://example.amazon.com/")!)
        let s = S3Signer(accessKeyID: Self.id, secretKey: Self.secret, region: "us-east-1",
                         service: "service", signsContentHash: false)
        s.sign(&r, date: try #require(ISO8601DateFormatter().date(from: "2015-08-30T12:36:00Z")))
        #expect(r.value(forHTTPHeaderField: "Authorization") ==
            "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
            + "SignedHeaders=host;x-amz-date, "
            + "Signature=7ab4567ae243ee168f6bf18206b2b40b61ce08277323168138fa113ed23c538e")
    }

    /// Same request signed by botocore's S3SigV4Auth (pipeline/.venv), path-style B2 URL.
    @Test func matchesBotocoreForAB2Grid() throws {
        let url = URL(string: "https://s3.us-west-004.backblazeb2.com/modeltrend-data/v3/gfs/2026120412/t2m/f006.bin")!
        var r = URLRequest(url: url)
        let region = try #require(S3Signer.region(fromHost: url.host()!))
        #expect(region == "us-west-004")
        S3Signer(accessKeyID: Self.id, secretKey: Self.secret, region: region)
            .sign(&r, date: try #require(ISO8601DateFormatter().date(from: "2026-12-04T21:30:05Z")))
        #expect(r.value(forHTTPHeaderField: "x-amz-date") == "20261204T213005Z")
        #expect(r.value(forHTTPHeaderField: "x-amz-content-sha256") ==
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
        #expect(r.value(forHTTPHeaderField: "Authorization") ==
            "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20261204/us-west-004/s3/aws4_request, "
            + "SignedHeaders=host;x-amz-content-sha256;x-amz-date, "
            + "Signature=d96706d6eb7455aa3304d00a4c38d25d23446f17125b6e8a144684ea07c29cd5")
    }
}
