import CryptoKit
import Foundation

/// AWS Signature Version 4 for GET requests, as S3-compatible stores (Backblaze B2) expect.
/// Used with a read-only key limited to the data bucket, so a private bucket can be read
/// without a public URL. Tested against botocore and AWS's published test vector.
public struct S3Signer: Sendable {
    public let accessKeyID: String
    public let secretKey: String
    public let region: String
    public let service: String
    /// S3 requires `x-amz-content-sha256`; the generic SigV4 test suite doesn't use it.
    public let signsContentHash: Bool

    public init(accessKeyID: String, secretKey: String, region: String,
                service: String = "s3", signsContentHash: Bool = true) {
        self.accessKeyID = accessKeyID; self.secretKey = secretKey; self.region = region
        self.service = service; self.signsContentHash = signsContentHash
    }

    /// Region from an S3 endpoint host like `s3.us-west-004.backblazeb2.com`.
    public static func region(fromHost host: String) -> String? {
        let parts = host.split(separator: ".")
        guard parts.count >= 3, parts[0] == "s3" else { return nil }
        return String(parts[1])
    }

    static let emptyPayloadHash = hex(SHA256.hash(data: Data()))

    public func sign(_ request: inout URLRequest, date: Date = .now) {
        guard let url = request.url, let host = url.host() else { return }
        let fmt = DateFormatter()
        fmt.locale = Locale(identifier: "en_US_POSIX")
        fmt.timeZone = TimeZone(identifier: "UTC")
        fmt.dateFormat = "yyyyMMdd'T'HHmmss'Z'"
        let amzDate = fmt.string(from: date)
        let day = String(amzDate.prefix(8))
        let hostHeader = url.port.map { "\(host):\($0)" } ?? host

        var headers: [(String, String)] = [("host", hostHeader)]
        if signsContentHash { headers.append(("x-amz-content-sha256", Self.emptyPayloadHash)) }
        headers.append(("x-amz-date", amzDate))
        let signedHeaders = headers.map(\.0).joined(separator: ";")
        let canonicalHeaders = headers.map { "\($0.0):\($0.1)\n" }.joined()
        let path = url.path(percentEncoded: true)
        let canonicalRequest = ["GET", path.isEmpty ? "/" : path, url.query(percentEncoded: true) ?? "",
                                canonicalHeaders, signedHeaders, Self.emptyPayloadHash].joined(separator: "\n")
        let scope = "\(day)/\(region)/\(service)/aws4_request"
        let stringToSign = ["AWS4-HMAC-SHA256", amzDate, scope,
                            Self.hex(SHA256.hash(data: Data(canonicalRequest.utf8)))].joined(separator: "\n")
        var key = SymmetricKey(data: Data("AWS4\(secretKey)".utf8))
        for part in [day, region, service, "aws4_request"] {
            key = SymmetricKey(data: Data(HMAC<SHA256>.authenticationCode(for: Data(part.utf8), using: key)))
        }
        let signature = Self.hex(HMAC<SHA256>.authenticationCode(for: Data(stringToSign.utf8), using: key))

        request.setValue(amzDate, forHTTPHeaderField: "x-amz-date")
        if signsContentHash { request.setValue(Self.emptyPayloadHash, forHTTPHeaderField: "x-amz-content-sha256") }
        request.setValue("AWS4-HMAC-SHA256 Credential=\(accessKeyID)/\(scope), SignedHeaders=\(signedHeaders), "
                         + "Signature=\(signature)", forHTTPHeaderField: "Authorization")
    }

    static func hex<D: Sequence>(_ bytes: D) -> String where D.Element == UInt8 {
        bytes.map { String(format: "%02x", $0) }.joined()
    }
}
