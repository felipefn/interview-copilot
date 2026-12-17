import Foundation
import Security

/// An API key in macOS Keychain. The default service holds the OpenAI key.
public struct OpenAICredentials: Sendable {
    let service: String

    public init(service: String = "com.interviewcopilot.openai") { self.service = service }

    public static let anthropic = OpenAICredentials(service: "com.interviewcopilot.anthropic")

    public enum CredentialError: LocalizedError {
        case invalid, unavailable

        public var errorDescription: String? {
            switch self {
            case .invalid: "Enter an API key without spaces."
            case .unavailable: "Could not access the API credential in macOS Keychain."
            }
        }
    }

    private var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: service,
         kSecAttrAccount as String: "api-key",
         kSecAttrSynchronizable as String: false]
    }

    public func exists() throws -> Bool {
        let status = SecItemCopyMatching(query as CFDictionary, nil)
        if status == errSecItemNotFound { return false }
        guard status == errSecSuccess else { throw CredentialError.unavailable }
        return true
    }

    public func read() throws -> String? {
        var request = query
        request[kSecReturnData as String] = true
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        let status = SecItemCopyMatching(request as CFDictionary, &item)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess, let data = item as? Data,
              let key = String(data: data, encoding: .utf8), Self.valid(key) else {
            throw CredentialError.unavailable
        }
        return key
    }

    static func valid(_ key: String) -> Bool {
        !key.isEmpty && key.utf8.count <= 4096 && key.utf8.allSatisfy { (33...126).contains($0) }
    }

    public func save(_ value: String) throws {
        let key = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard Self.valid(key) else { throw CredentialError.invalid }
        let data = Data(key.utf8)
        let attributes = [kSecValueData as String: data]
        let request = query
        var status = SecItemUpdate(request as CFDictionary, attributes as CFDictionary)
        if status == errSecItemNotFound {
            var item = request
            item[kSecValueData as String] = data
            status = SecItemAdd(item as CFDictionary, nil)
            if status == errSecDuplicateItem {
                status = SecItemUpdate(request as CFDictionary, attributes as CFDictionary)
            }
        }
        guard status == errSecSuccess else { throw CredentialError.unavailable }
    }

    public func remove() throws {
        let status = SecItemDelete(query as CFDictionary)
        guard status == errSecSuccess || status == errSecItemNotFound else { throw CredentialError.unavailable }
    }
}
