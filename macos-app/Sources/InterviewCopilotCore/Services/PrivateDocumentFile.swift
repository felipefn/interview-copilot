import Darwin
import Foundation

/// A single owner-only document with compare-and-replace across app instances.
struct PrivateDocumentFile: Sendable {
    enum Failure: Error { case unavailable, changed, invalidSize }

    let directory: URL
    let name: String
    let maximumBytes: Int

    var url: URL { directory.appending(path: name) }

    func load() throws -> Data? {
        let fd = try openDirectory(create: false)
        guard fd >= 0 else { return nil }
        defer { close(fd) }
        return try read(in: fd)
    }

    func replace(with bytes: Data?, matching accepts: (Data?) throws -> Bool) throws {
        if let bytes, bytes.count > maximumBytes { throw Failure.invalidSize }
        let directoryFD = try openDirectory(create: bytes != nil)
        guard directoryFD >= 0 else {
            guard try accepts(nil) else { throw Failure.changed }
            return
        }
        defer { close(directoryFD) }
        guard flock(directoryFD, LOCK_EX | LOCK_NB) == 0 else { throw Failure.changed }
        guard try accepts(read(in: directoryFD)) else { throw Failure.changed }

        guard let bytes else {
            if unlinkat(directoryFD, name, 0) != 0, errno != ENOENT { throw Failure.unavailable }
            return
        }
        let temporary = ".document-\(UUID().uuidString)"
        let fd = openat(directoryFD, temporary, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw Failure.unavailable }
        defer { unlinkat(directoryFD, temporary, 0) }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        guard fchmod(fd, 0o600) == 0 else { throw Failure.unavailable }
        try handle.write(contentsOf: bytes)
        try handle.synchronize()
        try handle.close()
        guard renameat(directoryFD, temporary, directoryFD, name) == 0 else { throw Failure.unavailable }
    }

    private func openDirectory(create: Bool) throws -> Int32 {
        if create {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
        }
        let fd = open(directory.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        if fd < 0, !create, errno == ENOENT { return -1 }
        guard fd >= 0 else { throw Failure.unavailable }
        var attributes = stat()
        guard fstat(fd, &attributes) == 0, attributes.st_uid == geteuid(), fchmod(fd, 0o700) == 0 else {
            close(fd)
            throw Failure.unavailable
        }
        if create {
            var folder = directory
            var values = URLResourceValues()
            values.isExcludedFromBackup = true
            try? folder.setResourceValues(values)
        }
        return fd
    }

    private func read(in directoryFD: Int32) throws -> Data? {
        let fd = openat(directoryFD, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        if fd < 0, errno == ENOENT { return nil }
        guard fd >= 0 else { throw Failure.unavailable }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        var attributes = stat()
        guard fstat(fd, &attributes) == 0, attributes.st_uid == geteuid(), attributes.st_nlink == 1,
              attributes.st_mode & S_IFMT == S_IFREG, fchmod(fd, 0o600) == 0 else {
            throw Failure.unavailable
        }
        let data = try handle.read(upToCount: maximumBytes + 1) ?? Data()
        guard data.count <= maximumBytes else { throw Failure.invalidSize }
        return data
    }
}
