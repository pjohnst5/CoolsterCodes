package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/aws/aws-sdk-go-v2/config"
	"github.com/aws/aws-sdk-go-v2/service/s3"
	"github.com/aws/smithy-go"
	"github.com/disintegration/imaging"
	"github.com/fsnotify/fsnotify"
	"github.com/sirupsen/logrus"
	"github.com/spf13/cobra"
	"golang.org/x/xerrors"
)

//////////////////////////////////////////////////////////////////////////////
//
// sync-media command
//
// Uploads all media (images, PDFs, videos, docs, etc.) under
// content/{articles,pages,images} to the configured S3 media bucket,
// mirroring the repo layout in object keys. Images are optimized (max 1200x1200,
// JPEG quality 85) in place before upload using the same rules as the old local
// build step. Objects are never removed from the bucket; delete them manually if
// you need to reclaim space.
//
//////////////////////////////////////////////////////////////////////////////

const (
	defaultConcurrency = 8
	mediaCacheControl  = "public, max-age=86400"
)

// mediaExtensions is the set of file extensions treated as "media" (i.e.
// non-code) that will be synced to S3. Keep in lowercase.
var mediaExtensions = map[string]bool{
	".png":  true,
	".jpg":  true,
	".jpeg": true,
	".gif":  true,
	".svg":  true,
	".webp": true,
	".ico":  true,
	".pdf":  true,
	".mp4":  true,
	".mov":  true,
	".webm": true,
	".mp3":  true,
	".wav":  true,
	".doc":  true,
	".docx": true,
	".xls":  true,
	".xlsx": true,
	".ppt":  true,
	".pptx": true,
	".zip":  true,
}

// syncMediaPrefixes are the repo-relative directory roots we sync from.
var syncMediaPrefixes = []string{
	"content/articles",
	"content/pages",
	"content/images",
}

type syncMediaFlags struct {
	bucket      string
	region      string
	profile     string
	dryRun      bool
	concurrency int
	watch       bool
	debounceMs  int
}

func newSyncMediaCommand() *cobra.Command {
	f := &syncMediaFlags{
		bucket:      os.Getenv("MEDIA_BUCKET"),
		region:      os.Getenv("AWS_REGION"),
		concurrency: defaultConcurrency,
		debounceMs:  750,
	}

	cmd := &cobra.Command{
		Use:   "sync-media",
		Short: "Sync local media (images, PDFs, videos, docs) to S3",
		Long: strings.TrimSpace(`
Walks content/{articles,pages,images}, optimizes source images in place, and uploads every
media file to the configured S3 bucket, mirroring the repo layout.
Objects are never deleted. Uses the AWS default credential chain
(AWS_PROFILE, browser login/SSO, or a GitHub Actions role).
Set MEDIA_BUCKET or pass --bucket. Reconcile local files against migrated
media before the first sync; changed local files overwrite matching keys.

With --watch, performs an initial sync and then keeps running, re-syncing
whenever a media file is added or changed under the media roots.
`),
		RunE: func(cmd *cobra.Command, _ []string) error {
			return runSyncMedia(cmd.Context(), f)
		},
	}

	cmd.Flags().StringVar(&f.bucket, "bucket", f.bucket, "S3 media bucket (or MEDIA_BUCKET)")
	cmd.Flags().StringVar(&f.region, "region", f.region, "AWS region (or AWS_REGION/profile region)")
	cmd.Flags().StringVar(&f.profile, "profile", "", "AWS shared configuration profile (or AWS_PROFILE)")
	cmd.Flags().BoolVar(&f.dryRun, "dry-run", false, "Log actions without uploading or modifying source files")
	cmd.Flags().IntVar(&f.concurrency, "concurrency", f.concurrency, "Number of parallel upload workers")
	cmd.Flags().BoolVar(&f.watch, "watch", false, "Keep running and re-sync on filesystem changes")
	cmd.Flags().IntVar(&f.debounceMs, "debounce-ms", f.debounceMs, "Debounce window for coalescing filesystem events (ms)")

	return cmd
}

func runSyncMedia(ctx context.Context, f *syncMediaFlags) error {
	log := getLog()

	if err := f.validate(); err != nil {
		return err
	}
	options := []func(*config.LoadOptions) error{}
	if f.region != "" {
		options = append(options, config.WithRegion(f.region))
	}
	if f.profile != "" {
		options = append(options, config.WithSharedConfigProfile(f.profile))
	}
	cfg, err := config.LoadDefaultConfig(ctx, options...)
	if err != nil {
		return xerrors.Errorf("loading AWS configuration (run aws login or aws sso login): %w", err)
	}
	if cfg.Region == "" {
		return xerrors.New("AWS region is required; set AWS_REGION or pass --region")
	}
	if _, err := cfg.Credentials.Retrieve(ctx); err != nil {
		return xerrors.Errorf("loading AWS credentials (run aws login or aws sso login for your profile): %w", err)
	}
	client := s3.NewFromConfig(cfg)
	if _, err := client.HeadBucket(ctx, &s3.HeadBucketInput{Bucket: aws.String(f.bucket)}); err != nil {
		return xerrors.Errorf("accessing media bucket %s (check bucket name and s3:ListBucket permission): %w", f.bucket, err)
	}

	if err := syncOnce(ctx, log, client, f); err != nil {
		return err
	}

	if !f.watch {
		return nil
	}
	return watchAndSync(ctx, log, client, f)
}

func (f *syncMediaFlags) validate() error {
	if strings.TrimSpace(f.bucket) == "" {
		return xerrors.New("S3 media bucket is required; set MEDIA_BUCKET or pass --bucket")
	}
	if f.concurrency < 1 || f.concurrency > 64 {
		return xerrors.New("--concurrency must be between 1 and 64")
	}
	if f.debounceMs < 1 {
		return xerrors.New("--debounce-ms must be positive")
	}
	return nil
}

type mediaStore interface {
	HeadObject(ctx context.Context, input *s3.HeadObjectInput, options ...func(*s3.Options)) (*s3.HeadObjectOutput, error)
	PutObject(ctx context.Context, input *s3.PutObjectInput, options ...func(*s3.Options)) (*s3.PutObjectOutput, error)
}

// syncOnce uploads changed media without deleting remote objects.
func syncOnce(
	ctx context.Context,
	log *logrus.Logger,
	client mediaStore,
	f *syncMediaFlags,
) error {
	local, err := collectLocalMedia(log)
	if err != nil {
		return err
	}
	log.Infof("Discovered %d local media files across %d prefixes", len(local), len(syncMediaPrefixes))

	uploaded, skipped, err := uploadAll(ctx, log, client, local, f)
	if err != nil {
		return err
	}
	log.Infof("Upload phase complete: uploaded=%d skipped=%d", uploaded, skipped)

	log.Infof("Sync complete: uploaded=%d skipped=%d dryRun=%v", uploaded, skipped, f.dryRun)
	return nil
}

// watchAndSync watches the media prefixes for filesystem changes and triggers
// a debounced syncOnce whenever media files are created, modified, or removed.
func watchAndSync(
	ctx context.Context,
	log *logrus.Logger,
	client mediaStore,
	f *syncMediaFlags,
) error {
	w, err := fsnotify.NewWatcher()
	if err != nil {
		return xerrors.Errorf("creating fs watcher: %w", err)
	}
	defer w.Close()

	// Add every existing directory under each media prefix. fsnotify is not
	// recursive on macOS/Linux, so we also add new directories as they appear.
	addDirsRecursively := func(root string) error {
		err := filepath.WalkDir(root, func(p string, d os.DirEntry, err error) error {
			if err != nil {
				return xerrors.Errorf("walking watch directory %s: %w", p, err)
			}
			if d.IsDir() {
				if addErr := w.Add(p); addErr != nil {
					return xerrors.Errorf("watching directory %s: %w", p, addErr)
				}
			}
			return nil
		})
		if err != nil {
			return xerrors.Errorf("adding watch directories: %w", err)
		}
		return nil
	}
	for _, prefix := range syncMediaPrefixes {
		// Watch the parent so an initially missing media root can be created.
		if err := w.Add(filepath.Dir(prefix)); err != nil {
			return xerrors.Errorf("watching media root parent: %w", err)
		}
		if _, err := os.Stat(prefix); errors.Is(err, os.ErrNotExist) {
			continue
		} else if err != nil {
			return xerrors.Errorf("checking watch root %s: %w", prefix, err)
		}
		if err := addDirsRecursively(prefix); err != nil {
			return err
		}
	}

	log.Infof("Watching for media changes under %v (debounce=%dms). Ctrl-C to stop.",
		syncMediaPrefixes, f.debounceMs)

	debounce := time.NewTimer(time.Hour)
	debounce.Stop()
	pending := false

	for {
		select {
		case <-ctx.Done():
			return nil

		case ev, ok := <-w.Events:
			if !ok {
				return nil
			}
			// If a new subdirectory was created, watch it too.
			if ev.Op&fsnotify.Create != 0 {
				if info, statErr := os.Stat(ev.Name); statErr == nil && info.IsDir() {
					if err := addDirsRecursively(ev.Name); err != nil {
						return err
					}
				}
			}
			// Only trigger for media file events (or dir events that touched media).
			if !isMediaPath(ev.Name) && !isLikelyDirEvent(ev) {
				continue
			}
			log.Debugf("watcher event: %s %s", ev.Op, ev.Name)
			if !pending {
				pending = true
			}
			debounce.Reset(time.Duration(f.debounceMs) * time.Millisecond)

		case err, ok := <-w.Errors:
			if !ok {
				return nil
			}
			log.Errorf("watcher error: %v", err)

		case <-debounce.C:
			pending = false
			log.Info("Media change detected; syncing...")
			if err := syncOnce(ctx, log, client, f); err != nil {
				log.Errorf("Sync failed: %v", err)
			}
		}
	}
}

func isMediaPath(p string) bool {
	return mediaExtensions[strings.ToLower(filepath.Ext(p))]
}

// isLikelyDirEvent returns true if the event has no file extension (usually a
// directory create/rename/remove that we still want to react to so newly
// dropped folders trigger a sync).
func isLikelyDirEvent(ev fsnotify.Event) bool {
	return filepath.Ext(ev.Name) == ""
}

// localMediaFile is a single file we intend to upload. Content is the bytes to
// upload (post-optimization for images) and SHA256 is the checksum of those bytes.
type localMediaFile struct {
	SourcePath  string // absolute or repo-relative path on disk
	ObjectKey   string // repo-relative, unix-style
	Content     []byte
	SHA256      string
	ContentType string
}

func collectLocalMedia(log *logrus.Logger) (map[string]*localMediaFile, error) {
	out := make(map[string]*localMediaFile)
	for _, prefix := range syncMediaPrefixes {
		if _, err := os.Stat(prefix); errors.Is(err, os.ErrNotExist) {
			log.Debugf("Skipping missing prefix: %s", prefix)
			continue
		}
		err := filepath.WalkDir(prefix, func(p string, d os.DirEntry, err error) error {
			if err != nil {
				return err
			}
			if d.IsDir() {
				return nil
			}
			ext := strings.ToLower(filepath.Ext(p))
			if !mediaExtensions[ext] {
				return nil
			}
			key := filepath.ToSlash(p)
			out[key] = &localMediaFile{
				SourcePath: p,
				ObjectKey:  key,
			}
			return nil
		})
		if err != nil {
			return nil, xerrors.Errorf("walking %s: %w", prefix, err)
		}
	}
	return out, nil
}

func uploadAll(
	ctx context.Context,
	log *logrus.Logger,
	client mediaStore,
	local map[string]*localMediaFile,
	f *syncMediaFlags,
) (int, int, error) {
	type result struct {
		key      string
		uploaded bool
		err      error
	}

	jobs := make(chan *localMediaFile)
	results := make(chan result)

	var wg sync.WaitGroup
	for range f.concurrency {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for m := range jobs {
				didUpload, uerr := uploadOne(ctx, log, client, m, f)
				results <- result{key: m.ObjectKey, uploaded: didUpload, err: uerr}
			}
		}()
	}

	go func() {
		for _, m := range local {
			jobs <- m
		}
		close(jobs)
		wg.Wait()
		close(results)
	}()

	var (
		uploaded int
		skipped  int
		firstErr error
	)
	for r := range results {
		if r.err != nil {
			log.Errorf("Upload failed for %s: %v", r.key, r.err)
			if firstErr == nil {
				firstErr = r.err
			}
			continue
		}
		if r.uploaded {
			uploaded++
		} else {
			skipped++
		}
	}
	return uploaded, skipped, firstErr
}

func uploadOne(
	ctx context.Context,
	log *logrus.Logger,
	client mediaStore,
	m *localMediaFile,
	f *syncMediaFlags,
) (bool, error) {
	// Prepare content (optimize images; read raw for everything else).
	if err := prepareContent(log, m, f.dryRun); err != nil {
		return false, err
	}

	if same, err := objectMatches(ctx, client, f.bucket, m); err != nil {
		return false, err
	} else if same {
		log.Debugf("Unchanged, skipping: %s", m.ObjectKey)
		return false, nil
	}

	if f.dryRun {
		log.Infof("[dry-run] Would upload %s (%d bytes)", m.ObjectKey, len(m.Content))
		return true, nil
	}

	_, err := client.PutObject(ctx, &s3.PutObjectInput{
		Bucket:       aws.String(f.bucket),
		Key:          aws.String(m.ObjectKey),
		Body:         bytes.NewReader(m.Content),
		ContentType:  aws.String(m.ContentType),
		CacheControl: aws.String(mediaCacheControl),
		Metadata:     map[string]string{"sha256": m.SHA256},
	})
	if err != nil {
		return false, xerrors.Errorf("uploading %s: %w", m.ObjectKey, err)
	}
	log.Infof("Uploaded %s (%d bytes)", m.ObjectKey, len(m.Content))
	return true, nil
}

// prepareContent reads the source file and, for JPEG/PNG images that exceed
// MaxImageWidth/MaxImageHeight, resizes them using the same rules as the old
// local mphoto step. The optimized bytes replace the source unless dryRun is set,
// and are stored on the localMediaFile.
func prepareContent(log *logrus.Logger, m *localMediaFile, dryRun bool) error {
	raw, err := os.ReadFile(m.SourcePath)
	if err != nil {
		return xerrors.Errorf("reading %s: %w", m.SourcePath, err)
	}

	ext := strings.ToLower(filepath.Ext(m.SourcePath))
	m.ContentType = contentTypeForExt(ext)

	optimized, ok, err := maybeOptimizeImage(log, m.SourcePath, ext, raw)
	if err != nil {
		return err
	}
	if ok {
		if !dryRun {
			if err := saveOptimizedImage(m.SourcePath, optimized); err != nil {
				return err
			}
		}
		m.Content = optimized
	} else {
		m.Content = raw
	}

	sum := sha256.Sum256(m.Content)
	m.SHA256 = hex.EncodeToString(sum[:])
	return nil
}

func saveOptimizedImage(path string, content []byte) error {
	info, err := os.Stat(path)
	if err != nil {
		return xerrors.Errorf("checking source image %s: %w", path, err)
	}
	// Replace atomically so a failed write cannot truncate the source image.
	tmp, err := os.CreateTemp(filepath.Dir(path), ".optimized-image-*")
	if err != nil {
		return xerrors.Errorf("creating temporary image for %s: %w", path, err)
	}
	defer os.Remove(tmp.Name())
	defer tmp.Close()

	if _, err := tmp.Write(content); err != nil {
		return xerrors.Errorf("writing optimized image %s: %w", path, err)
	}
	if err := tmp.Chmod(info.Mode().Perm()); err != nil {
		return xerrors.Errorf("preserving image permissions for %s: %w", path, err)
	}
	if err := tmp.Close(); err != nil {
		return xerrors.Errorf("closing optimized image %s: %w", path, err)
	}
	if err := os.Rename(tmp.Name(), path); err != nil {
		return xerrors.Errorf("replacing source image %s: %w", path, err)
	}
	return nil
}

func maybeOptimizeImage(log *logrus.Logger, path, ext string, raw []byte) ([]byte, bool, error) {
	if ext != ".jpg" && ext != ".jpeg" && ext != ".png" {
		return nil, false, nil
	}
	img, err := imaging.Decode(bytes.NewReader(raw), imaging.AutoOrientation(true))
	if err != nil {
		// Non-decodable image — upload as-is.
		log.Debugf("Could not decode image %s, uploading as-is: %v", path, err)
		return nil, false, nil
	}
	b := img.Bounds()
	if b.Dx() <= MaxImageWidth && b.Dy() <= MaxImageHeight {
		return nil, false, nil
	}
	newW, newH := calculateOptimizedDims(b.Dx(), b.Dy(), MaxImageWidth, MaxImageHeight)
	log.Infof("Optimizing %s from %dx%d to %dx%d", path, b.Dx(), b.Dy(), newW, newH)
	resized := imaging.Resize(img, newW, newH, imaging.Lanczos)

	var buf bytes.Buffer
	switch ext {
	case ".jpg", ".jpeg":
		if err := imaging.Encode(&buf, resized, imaging.JPEG, imaging.JPEGQuality(ImageQuality)); err != nil {
			return nil, false, xerrors.Errorf("encoding JPEG %s: %w", path, err)
		}
	case ".png":
		if err := imaging.Encode(&buf, resized, imaging.PNG); err != nil {
			return nil, false, xerrors.Errorf("encoding PNG %s: %w", path, err)
		}
	}
	return buf.Bytes(), true, nil
}

// calculateOptimizedDims scales (w,h) to fit inside (maxW,maxH) preserving
// aspect ratio. It mirrors mphoto.calculateNewDimensions.
func calculateOptimizedDims(w, h, maxW, maxH int) (int, int) {
	if w <= maxW && h <= maxH {
		return w, h
	}
	ratioW := float64(maxW) / float64(w)
	ratioH := float64(maxH) / float64(h)
	ratio := ratioW
	if ratioH < ratio {
		ratio = ratioH
	}
	return int(float64(w) * ratio), int(float64(h) * ratio)
}

func objectMatches(ctx context.Context, client mediaStore, bucket string, m *localMediaFile) (bool, error) {
	props, err := client.HeadObject(ctx, &s3.HeadObjectInput{
		Bucket: aws.String(bucket),
		Key:    aws.String(m.ObjectKey),
	})
	if err != nil {
		var apiErr smithy.APIError
		if errors.As(err, &apiErr) && (apiErr.ErrorCode() == "NotFound" || apiErr.ErrorCode() == "NoSuchKey") {
			return false, nil
		}
		return false, xerrors.Errorf("HEAD s3://%s/%s: %w", bucket, m.ObjectKey, err)
	}
	return props.Metadata["sha256"] == m.SHA256 &&
		aws.ToString(props.ContentType) == m.ContentType &&
		aws.ToString(props.CacheControl) == mediaCacheControl, nil
}

func contentTypeForExt(ext string) string {
	switch ext {
	case ".png":
		return "image/png"
	case ".jpg", ".jpeg":
		return "image/jpeg"
	case ".gif":
		return "image/gif"
	case ".svg":
		return "image/svg+xml"
	case ".webp":
		return "image/webp"
	case ".ico":
		return "image/x-icon"
	case ".pdf":
		return "application/pdf"
	case ".mp4":
		return "video/mp4"
	case ".mov":
		return "video/quicktime"
	case ".webm":
		return "video/webm"
	case ".mp3":
		return "audio/mpeg"
	case ".wav":
		return "audio/wav"
	case ".doc":
		return "application/msword"
	case ".docx":
		return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
	case ".xls":
		return "application/vnd.ms-excel"
	case ".xlsx":
		return "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
	case ".ppt":
		return "application/vnd.ms-powerpoint"
	case ".pptx":
		return "application/vnd.openxmlformats-officedocument.presentationml.presentation"
	case ".zip":
		return "application/zip"
	default:
		return "application/octet-stream"
	}
}
