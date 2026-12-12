package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"image"
	"io"
	"os"
	"path/filepath"
	"testing"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/aws/aws-sdk-go-v2/service/s3"
	"github.com/aws/smithy-go"
	"github.com/disintegration/imaging"
	"github.com/stretchr/testify/require"
	"golang.org/x/xerrors"
)

func TestUploadMediaOptimizesSourceImages(t *testing.T) {
	for _, tt := range []struct {
		name   string
		ext    string
		width  int
		height int
		dryRun bool
	}{
		{"wide JPEG", ".jpg", MaxImageWidth + 200, 400, false},
		{"tall JPEG", ".jpeg", 400, MaxImageHeight + 200, false},
		{"large PNG", ".png", MaxImageWidth + 200, MaxImageHeight + 200, false},
		{"small image", ".png", 40, 20, false},
		{"dry run", ".jpg", MaxImageWidth + 200, 400, true},
	} {
		t.Run(tt.name, func(t *testing.T) {
			path := filepath.Join(t.TempDir(), "image"+tt.ext)
			require.NoError(t, imaging.Save(image.NewRGBA(image.Rect(0, 0, tt.width, tt.height)), path))
			require.NoError(t, os.Chmod(path, 0o640))
			original, err := os.ReadFile(path)
			require.NoError(t, err)
			before, err := os.Stat(path)
			require.NoError(t, err)

			store := &fakeMediaStore{headErr: &smithy.GenericAPIError{Code: "NotFound"}}
			m := &localMediaFile{SourcePath: path, ObjectKey: "content/images/image" + tt.ext}
			flags := &syncMediaFlags{bucket: "media-bucket", dryRun: tt.dryRun}
			uploaded, err := uploadOne(t.Context(), getLog(), store, m, flags)
			require.NoError(t, err)
			require.True(t, uploaded)
			saved, err := os.ReadFile(path)
			require.NoError(t, err)
			after, err := os.Stat(path)
			require.NoError(t, err)
			require.Equal(t, before.Mode().Perm(), after.Mode().Perm())

			if tt.dryRun || (tt.width <= MaxImageWidth && tt.height <= MaxImageHeight) {
				require.Equal(t, original, saved)
				require.Equal(t, before.ModTime(), after.ModTime())
			} else {
				require.NotEqual(t, original, saved)
				require.Equal(t, m.Content, saved)
			}
			optimized, err := imaging.Decode(bytes.NewReader(m.Content))
			require.NoError(t, err)
			width, height := calculateOptimizedDims(tt.width, tt.height, MaxImageWidth, MaxImageHeight)
			require.Equal(t, image.Rect(0, 0, width, height), optimized.Bounds())

			if tt.dryRun {
				require.Empty(t, store.puts)
				return
			}
			require.Equal(t, saved, store.body)
			store.headErr = nil
			store.head = &s3.HeadObjectOutput{
				Metadata:     map[string]string{"sha256": m.SHA256},
				ContentType:  aws.String(m.ContentType),
				CacheControl: aws.String(mediaCacheControl),
			}
			next := &localMediaFile{SourcePath: path, ObjectKey: m.ObjectKey}
			uploaded, err = uploadOne(t.Context(), getLog(), store, next, flags)
			require.NoError(t, err)
			require.False(t, uploaded)
			require.Len(t, store.puts, 1)
			require.Equal(t, m.Content, next.Content)
			final, err := os.Stat(path)
			require.NoError(t, err)
			require.Equal(t, after.ModTime(), final.ModTime())
			entries, err := os.ReadDir(filepath.Dir(path))
			require.NoError(t, err)
			require.Len(t, entries, 1)
		})
	}
}

type fakeMediaStore struct {
	head    *s3.HeadObjectOutput
	headErr error
	putErr  error
	puts    []*s3.PutObjectInput
	body    []byte
}

func (s *fakeMediaStore) HeadObject(context.Context, *s3.HeadObjectInput, ...func(*s3.Options)) (*s3.HeadObjectOutput, error) {
	return s.head, s.headErr
}

func (s *fakeMediaStore) PutObject(_ context.Context, input *s3.PutObjectInput, _ ...func(*s3.Options)) (*s3.PutObjectOutput, error) {
	s.puts = append(s.puts, input)
	body, err := io.ReadAll(input.Body)
	if err != nil {
		return nil, xerrors.Errorf("reading upload body: %w", err)
	}
	s.body = body
	return &s3.PutObjectOutput{}, s.putErr
}

func TestUploadMedia(t *testing.T) {
	data := []byte("%PDF-test")
	hash := sha256.Sum256(data)
	checksum := hex.EncodeToString(hash[:])
	path := filepath.Join(t.TempDir(), "document.pdf")
	require.NoError(t, os.WriteFile(path, data, 0o600))

	for _, tt := range []struct {
		name     string
		head     *s3.HeadObjectOutput
		headErr  error
		putErr   error
		dryRun   bool
		uploaded bool
		wantErr  string
		wantPuts int
	}{
		{
			name: "unchanged",
			head: &s3.HeadObjectOutput{
				Metadata:     map[string]string{"sha256": checksum},
				ContentType:  aws.String("application/pdf"),
				CacheControl: aws.String(mediaCacheControl),
			},
		},
		{
			name:     "new object",
			headErr:  &smithy.GenericAPIError{Code: "NotFound", Message: "missing"},
			uploaded: true,
			wantPuts: 1,
		},
		{
			name:     "changed content",
			head:     &s3.HeadObjectOutput{Metadata: map[string]string{"sha256": "old"}},
			uploaded: true,
			wantPuts: 1,
		},
		{
			name: "refresh headers",
			head: &s3.HeadObjectOutput{
				Metadata: map[string]string{"sha256": checksum},
			},
			uploaded: true,
			wantPuts: 1,
		},
		{
			name:     "dry run never uploads",
			headErr:  &smithy.GenericAPIError{Code: "NoSuchKey", Message: "missing"},
			dryRun:   true,
			uploaded: true,
		},
		{
			name:    "access denied is not missing",
			headErr: &smithy.GenericAPIError{Code: "AccessDenied", Message: "denied"},
			wantErr: "AccessDenied",
		},
		{
			name:    "network error",
			headErr: xerrors.New("connection failed"),
			wantErr: "connection failed",
		},
		{
			name:     "upload failure",
			headErr:  &smithy.GenericAPIError{Code: "NotFound", Message: "missing"},
			putErr:   xerrors.New("upload failed"),
			wantErr:  "upload failed",
			wantPuts: 1,
		},
	} {
		t.Run(tt.name, func(t *testing.T) {
			store := &fakeMediaStore{head: tt.head, headErr: tt.headErr, putErr: tt.putErr}
			m := &localMediaFile{SourcePath: path, ObjectKey: "content/pages/test/document.pdf"}
			uploaded, err := uploadOne(t.Context(), getLog(), store, m, &syncMediaFlags{
				bucket: "media-bucket", dryRun: tt.dryRun,
			})
			if tt.wantErr != "" {
				require.ErrorContains(t, err, tt.wantErr)
			} else {
				require.NoError(t, err)
			}
			require.Equal(t, tt.uploaded, uploaded)
			require.Len(t, store.puts, tt.wantPuts)
			if tt.wantPuts > 0 {
				input := store.puts[0]
				require.Equal(t, "media-bucket", aws.ToString(input.Bucket))
				require.Equal(t, m.ObjectKey, aws.ToString(input.Key))
				require.Equal(t, "application/pdf", aws.ToString(input.ContentType))
				require.Equal(t, mediaCacheControl, aws.ToString(input.CacheControl))
				require.Equal(t, checksum, input.Metadata["sha256"])
				require.Equal(t, data, store.body)
			}
		})
	}
}

func TestSyncMediaRejectsInvalidConfiguration(t *testing.T) {
	for _, tt := range []struct {
		name  string
		flags syncMediaFlags
		err   string
	}{
		{"missing bucket", syncMediaFlags{}, "bucket is required"},
		{"zero concurrency", syncMediaFlags{bucket: "media", debounceMs: 750}, "concurrency"},
		{"negative debounce", syncMediaFlags{bucket: "media", concurrency: 8, debounceMs: -1}, "debounce"},
	} {
		t.Run(tt.name, func(t *testing.T) {
			require.ErrorContains(t, runSyncMedia(t.Context(), &tt.flags), tt.err)
		})
	}
}
