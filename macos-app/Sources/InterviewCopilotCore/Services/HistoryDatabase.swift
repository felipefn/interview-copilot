import Darwin
import Foundation
import SQLite3

// Confined to the history actor. The file lock prevents a second app instance
// from recovering a session that the first instance is still recording.
final class HistoryDatabase {
    enum Value {
        case text(String), number(Double), blob(Data), null

        static func date(_ date: Date) -> Self { .number(date.timeIntervalSince1970) }
        static func optionalText(_ string: String?) -> Self { string.map(Self.text) ?? .null }
    }

    struct Row {
        let statement: OpaquePointer

        func text(_ index: Int32) -> String? {
            guard let pointer = sqlite3_column_text(statement, index) else { return nil }
            let count = Int(sqlite3_column_bytes(statement, index))
            return String(decoding: UnsafeBufferPointer(start: pointer, count: count), as: UTF8.self)
        }

        func requiredText(_ index: Int32) throws -> String {
            guard let text = text(index) else { throw HistoryError.unavailable }
            return text
        }

        func date(_ index: Int32) -> Date {
            Date(timeIntervalSince1970: sqlite3_column_double(statement, index))
        }

        func optionalDate(_ index: Int32) -> Date? {
            sqlite3_column_type(statement, index) == SQLITE_NULL ? nil : date(index)
        }

        func integer(_ index: Int32) -> Int { Int(sqlite3_column_int(statement, index)) }

        func data(_ index: Int32) throws -> Data {
            guard let bytes = sqlite3_column_blob(statement, index) else { throw HistoryError.unavailable }
            return Data(bytes: bytes, count: Int(sqlite3_column_bytes(statement, index)))
        }
    }

    private let connection: OpaquePointer
    private let lock: Int32
    private static let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

    init(file: URL) throws {
        let directory = file.deletingLastPathComponent()
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        let directoryFD = open(directory.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard directoryFD >= 0 else { throw HistoryError.unavailable }
        defer { Darwin.close(directoryFD) }
        var attributes = stat()
        guard fstat(directoryFD, &attributes) == 0, attributes.st_uid == geteuid(),
              fchmod(directoryFD, 0o700) == 0 else { throw HistoryError.unavailable }
        var backupDirectory = directory
        var resource = URLResourceValues()
        resource.isExcludedFromBackup = true
        try? backupDirectory.setResourceValues(resource)

        let lock = try Self.privateFile(in: directoryFD, named: ".lock", create: true)
        var opened = false
        defer { if !opened { Darwin.close(lock) } }
        guard flock(lock, LOCK_EX | LOCK_NB) == 0 else { throw HistoryError.unavailable }

        let databaseFD = try Self.privateFile(in: directoryFD, named: file.lastPathComponent, create: true)
        defer { Darwin.close(databaseFD) }
        // SQLite may need these files for recovery. Tighten access before SQLite reads them.
        for suffix in ["-journal", "-wal", "-shm"] {
            let fd = try Self.privateFile(in: directoryFD, named: file.lastPathComponent + suffix, create: false)
            if fd >= 0 { Darwin.close(fd) }
        }

        // macOS may expose the real parent through an ancestor alias such as /var.
        // Resolve that parent while keeping the database filename subject to NOFOLLOW.
        guard let resolved = realpath(directory.path, nil) else { throw HistoryError.unavailable }
        defer { free(resolved) }
        let databasePath = String(cString: resolved) + "/" + file.lastPathComponent
        var connection: OpaquePointer?
        guard sqlite3_open_v2(databasePath, &connection, SQLITE_OPEN_READWRITE | SQLITE_OPEN_NOFOLLOW, nil) == SQLITE_OK,
              let connection else {
            sqlite3_close(connection)
            throw HistoryError.unavailable
        }
        self.lock = lock
        self.connection = connection
        opened = true
    }

    private static func privateFile(in directory: Int32, named name: String, create: Bool) throws -> Int32 {
        let flags = O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK | (create ? O_RDWR | O_CREAT : O_RDONLY)
        let fd = openat(directory, name, flags, 0o600)
        if fd < 0 && !create && errno == ENOENT { return -1 }
        guard fd >= 0 else { throw HistoryError.unavailable }
        var attributes = stat()
        guard fstat(fd, &attributes) == 0, attributes.st_mode & S_IFMT == S_IFREG,
              attributes.st_nlink == 1, attributes.st_uid == geteuid(), fchmod(fd, 0o600) == 0 else {
            Darwin.close(fd)
            throw HistoryError.unavailable
        }
        return fd
    }

    deinit {
        sqlite3_close(connection)
        Darwin.close(lock)
    }

    func run(_ sql: String) throws {
        guard sqlite3_exec(connection, sql, nil, nil, nil) == SQLITE_OK else { throw HistoryError.unavailable }
    }

    func run(_ sql: String, _ arguments: [Value]) throws {
        _ = try fetch(sql, arguments) { _ in () }
    }

    func fetch<T>(_ sql: String, _ arguments: [Value] = [], _ read: (Row) throws -> T) throws -> [T] {
        var statement: OpaquePointer?
        guard sqlite3_prepare_v2(connection, sql, -1, &statement, nil) == SQLITE_OK,
              let statement else { throw HistoryError.unavailable }
        defer { sqlite3_finalize(statement) }
        for (index, argument) in arguments.enumerated() {
            let position = Int32(index + 1)
            let code: Int32
            switch argument {
            case .text(let text):
                code = text.withCString {
                    sqlite3_bind_text(statement, position, $0, Int32(text.utf8.count), Self.transient)
                }
            case .number(let number):
                code = sqlite3_bind_double(statement, position, number)
            case .blob(let data):
                code = data.withUnsafeBytes {
                    sqlite3_bind_blob(statement, position, $0.baseAddress, Int32($0.count), Self.transient)
                }
            case .null:
                code = sqlite3_bind_null(statement, position)
            }
            guard code == SQLITE_OK else { throw HistoryError.unavailable }
        }
        var results: [T] = []
        var code = sqlite3_step(statement)
        while code == SQLITE_ROW {
            results.append(try read(Row(statement: statement)))
            code = sqlite3_step(statement)
        }
        guard code == SQLITE_DONE else { throw HistoryError.unavailable }
        return results
    }

    func transaction(_ work: () throws -> Void) throws {
        try run("BEGIN IMMEDIATE")
        do {
            try work()
            try run("COMMIT")
        } catch {
            try? run("ROLLBACK")
            throw error
        }
    }
}
