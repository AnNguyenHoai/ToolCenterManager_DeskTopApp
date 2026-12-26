# The two tools of backup.sh, in fixed versions, whatever Ubuntu itself offers.
FROM rclone/rclone:1.76.1 AS rclone

FROM restic/restic:0.20.0
COPY --from=rclone /usr/local/bin/rclone /usr/bin/rclone
ENTRYPOINT []
