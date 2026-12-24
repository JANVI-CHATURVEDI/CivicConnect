/* CivicConnect interface behaviour. No frameworks, no hidden state. */
(function () {
  "use strict";

  function $(selector, root) {
    return (root || document).querySelector(selector);
  }

  function $all(selector, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(selector));
  }

  function escapeText(value) {
    return String(value || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function debounce(fn, wait) {
    var timer = null;
    return function () {
      var args = arguments;
      var context = this;
      clearTimeout(timer);
      timer = setTimeout(function () {
        fn.apply(context, args);
      }, wait);
    };
  }

  function csrfToken() {
    var input = $('input[name="csrfmiddlewaretoken"]');
    return input ? input.value : "";
  }

  function animateValue(element, start, end, duration, options) {
    options = options || {};
    var decimals = options.decimals || 0;
    var suffix = options.suffix || "";
    var startTime = null;
    var range = end - start;
    var finished = false;

    function format(value) {
      return value.toLocaleString(undefined, {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals
      }) + suffix;
    }

    function finish() {
      if (finished) return;
      finished = true;
      element.textContent = format(end);
    }

    /* Safety net: requestAnimationFrame does not run in background
       tabs, so guarantee the real value is written even if frames stall. */
    var safety = setTimeout(finish, duration + 500);

    function step(currentTime) {
      if (finished) return;
      if (!startTime) startTime = currentTime;
      var progress = Math.min((currentTime - startTime) / duration, 1);
      /* Ease-out quint: fast start, gentle settle. */
      var eased = 1 - Math.pow(1 - progress, 5);
      var current = start + range * eased;
      element.textContent = format(current);
      if (progress < 1) {
        requestAnimationFrame(step);
      } else {
        finish();
        clearTimeout(safety);
      }
    }

    requestAnimationFrame(step);
  }

  var menuToggle = $("#menuToggle");
  var mainNav = $("#mainNav");
  var siteHeader = $(".site-header");
  
  if (siteHeader && document.body.classList.contains("home-page")) {
    var syncHomeHeader = function () {
      siteHeader.classList.toggle("is-scrolled", window.scrollY > 24);
    };
    window.addEventListener("scroll", syncHomeHeader, { passive: true });
    syncHomeHeader();
  }

  if (menuToggle && mainNav) {
    var setMenu = function (open) {
      mainNav.classList.toggle("is-open", open);
      menuToggle.setAttribute("aria-expanded", open ? "true" : "false");
      menuToggle.setAttribute("aria-label", open ? "Close navigation" : "Open navigation");
    };

    $all("[data-menu-cancel]").forEach(function (button) {
      button.addEventListener("click", function () {
        setMenu(false);
        menuToggle.focus();
      });
    });

    menuToggle.addEventListener("click", function (event) {
      var open = !mainNav.classList.contains("is-open");
      setMenu(open);

      if (open && event.detail === 0) {
        var firstLink = $("a", mainNav);
        if (firstLink) firstLink.focus({ preventScroll: true });
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && mainNav.classList.contains("is-open")) {
        setMenu(false);
        menuToggle.focus();
        return;
      }

      if (event.key === "Tab" && mainNav.classList.contains("is-open") && window.matchMedia("(max-width: 1100px)").matches) {
        var headerFocusables = $all("a[href], button:not(:disabled), summary", siteHeader).filter(function (element) {
          return element.getClientRects().length > 0;
        });
        var firstFocusable = headerFocusables[0];
        var lastFocusable = headerFocusables[headerFocusables.length - 1];

        if (event.shiftKey && document.activeElement === firstFocusable) {
          event.preventDefault();
          lastFocusable.focus();
        } else if (!event.shiftKey && document.activeElement === lastFocusable) {
          event.preventDefault();
          firstFocusable.focus();
        }
      }
    });

    var desktopNavigation = window.matchMedia("(min-width: 1101px)");
    desktopNavigation.addEventListener("change", function (event) {
      if (event.matches && mainNav.classList.contains("is-open")) setMenu(false);
    });

    document.addEventListener("click", function (event) {
      if (mainNav.classList.contains("is-open") && 
          !mainNav.contains(event.target) && 
          !menuToggle.contains(event.target)) {
        setMenu(false);
      }
    });
  }

  /* Staff dropdown (<details>) should dismiss like a menu, not stay pinned open. */
  $all("details.staff-menu").forEach(function (menu) {
    document.addEventListener("click", function (event) {
      if (menu.open && !menu.contains(event.target)) menu.open = false;
    });
    menu.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && menu.open) {
        event.stopPropagation();
        menu.open = false;
        var summary = $("summary", menu);
        if (summary) summary.focus();
      }
    });
  });

  /* Keep important confirmations and errors visible until dismissed. */
  $all(".messages .message").forEach(function (message) {
    
    var closeButton = document.createElement("button");
    closeButton.textContent = "×";
    closeButton.className = "btn-ghost btn-sm";
    closeButton.type = "button";
    closeButton.style.cssText = "min-height: 24px; padding: 2px 8px; margin-left: auto;";
    closeButton.setAttribute("aria-label", "Dismiss message");
    
    closeButton.addEventListener("click", function() {
      dismissMessage(message);
    });
    
    message.appendChild(closeButton);
  });
  
  function dismissMessage(message) {
    message.style.opacity = "0";
    message.style.transform = "translateX(100%) scale(0.9)";
    setTimeout(function () {
      if (message.parentNode) message.parentNode.removeChild(message);
    }, 320);
  }

  if ('IntersectionObserver' in window) {
    var numberObserver = new IntersectionObserver(function(entries) {
      entries.forEach(function(entry) {
        if (entry.isIntersecting && !entry.target.dataset.animated) {
          entry.target.dataset.animated = "true";
          var text = entry.target.textContent.replace(/,/g, "").trim();
          /* Only count plain integers — never "91.5h", "—" or labels. */
          if (/^\d+$/.test(text)) {
            var value = parseInt(text, 10);
            if (value > 0) {
              animateValue(entry.target, 0, value, 1200);
            }
          }
        }
      });
    }, { threshold: 0.5 });
    
    $all(".stat-value").forEach(function(el) {
      numberObserver.observe(el);
    });
  }

  $all(".timeline li").forEach(function(item, index) {
    item.style.setProperty("--index", index);
  });
  
  $all(".live-list li").forEach(function(item, index) {
    item.style.setProperty("--index", index);
  });
  
  $all(".auth-points li").forEach(function(item, index) {
    item.style.setProperty("--index", index);
  });

  $all(".trend-bar").forEach(function(bar, index) {
    bar.style.setProperty("--index", index);
  });
  
  $all(".breakdown-bar span").forEach(function(fill, index) {
    fill.style.setProperty("--index", index);
  });
  
  $all(".bar-fill").forEach(function(fill, index) {
    fill.style.setProperty("--index", index);
  });

  $all("[data-copy-url]").forEach(function (button) {
    button.addEventListener("click", async function (event) {
      event.preventDefault();
      var text = window.location.href;
      var originalText = button.textContent;
      
      try {
        await navigator.clipboard.writeText(text);
        button.textContent = "✓ Copied";
        button.style.color = "var(--success)";
        setTimeout(function () {
          button.textContent = originalText;
          button.style.color = "";
        }, 2000);
      } catch (error) {
        var input = document.createElement("input");
        input.value = text;
        input.style.position = "fixed";
        input.style.top = "-1000px";
        document.body.appendChild(input);
        input.select();
        try {
          document.execCommand("copy");
          button.textContent = "✓ Copied";
          button.style.color = "var(--success)";
          setTimeout(function () {
            button.textContent = originalText;
            button.style.color = "";
          }, 2000);
        } catch (e) {
          window.prompt("Copy this link:", text);
        }
        document.body.removeChild(input);
      }
    });
  });

  $all("[data-compare]").forEach(function (comparison) {
    var range = $("input[type=range]", comparison);
    var after = $(".after", comparison);
    if (!range || !after) return;
    
    function update() {
      comparison.style.setProperty("--split", range.value + "%");
      range.setAttribute("aria-valuenow", range.value);
    }
    
    range.addEventListener("input", update);
    range.addEventListener("change", update);
    
    range.setAttribute("aria-valuemin", "0");
    range.setAttribute("aria-valuemax", "100");
    
    update();
  });

  var photoInput = $("#id_image");
  var photoPreview = $("#photoPreview");
  
  if (photoInput && photoPreview) {
    var previewList = $(".photo-preview-list", photoPreview) || photoPreview;
    var previewUrls = [];
    var uploadZone = photoInput.closest(".upload-zone");

    function clearPreviews() {
      previewUrls.forEach(function (url) { URL.revokeObjectURL(url); });
      previewUrls = [];
      previewList.innerHTML = "";
      photoPreview.hidden = true;
      if (uploadZone) uploadZone.classList.remove("has-file");
    }

    photoInput.addEventListener("change", function () {
      clearPreviews();
      var files = Array.prototype.slice.call(photoInput.files || []);
      if (!files.length) return;

      var maxMb = parseInt(photoInput.getAttribute("data-max-mb"), 10) || 5;
      for (var i = 0; i < files.length; i++) {
        var file = files[i];
        if (!/^image\/(jpeg|png|webp)$/.test(file.type)) {
          alert("Please select only JPEG, PNG, or WebP images.");
          photoInput.value = "";
          return;
        }
        if (file.size > maxMb * 1024 * 1024) {
          alert("Each image must be " + maxMb + " MB or smaller.");
          photoInput.value = "";
          return;
        }
      }

      files.forEach(function (file) {
        var url = URL.createObjectURL(file);
        previewUrls.push(url);
        var img = document.createElement("img");
        img.src = url;
        img.alt = "Selected photo preview: " + file.name;
        img.style.maxWidth = "160px";
        img.style.maxHeight = "120px";
        img.style.objectFit = "cover";
        img.style.borderRadius = "8px";
        previewList.appendChild(img);
      });
      photoPreview.hidden = false;
      if (uploadZone) uploadZone.classList.add("has-file");
    });

    var clearPreview = $("[data-clear-preview]", photoPreview);
    if (clearPreview) {
      clearPreview.addEventListener("click", function () {
        photoInput.value = "";
        clearPreviews();
      });
    }
    
    if (uploadZone) {
      uploadZone.addEventListener("dragover", function(e) {
        e.preventDefault();
        uploadZone.style.borderColor = "var(--accent)";
        uploadZone.style.background = "var(--accent-soft)";
      });
      
      uploadZone.addEventListener("dragleave", function() {
        uploadZone.style.borderColor = "";
        uploadZone.style.background = "";
      });
      
      uploadZone.addEventListener("drop", function(e) {
        e.preventDefault();
        uploadZone.style.borderColor = "";
        uploadZone.style.background = "";
        
        if (e.dataTransfer.files.length > 0) {
          photoInput.files = e.dataTransfer.files;
          photoInput.dispatchEvent(new Event("change"));
        }
      });
    }
  }

  var reportForm = $("#reportForm");
  var saveFormDraftNow = null;
  
  if (reportForm) {
    var categoryInputs = $all('input[name="category"]', reportForm);
    var otherIssueRow = $("#otherIssueRow");

    function syncOtherIssue() {
      if (!otherIssueRow) return;
      var selected = categoryInputs.filter(function (input) {
        return input.checked;
      })[0];
      otherIssueRow.hidden = !selected || selected.value !== "other";
    }
    
    categoryInputs.forEach(function (input) {
      input.addEventListener("change", syncOtherIssue);
    });
    syncOtherIssue();

    initReportMap(reportForm);
    initTriagePanel(reportForm);
    initQuickDraft(reportForm);
    
    reportForm.addEventListener("submit", function(event) {
      var latInput = $('input[name="latitude"]', reportForm);
      var lonInput = $('input[name="longitude"]', reportForm);
      var lat = parseFloat(latInput && latInput.value);
      var lon = parseFloat(lonInput && lonInput.value);
      if (!isFinite(lat) || !isFinite(lon) || lat < -90 || lat > 90 || lon < -180 || lon > 180) {
        event.preventDefault();
        var locationStatus = $("#locationStatus");
        if (locationStatus) {
          locationStatus.textContent =
            "Location is required. Choose the exact spot on the map or press \"Use my location\" before submitting.";
          locationStatus.style.color = "var(--danger, #b42318)";
        }
        var locationMap = $("#locationMap");
        if (locationMap && locationMap.scrollIntoView) {
          locationMap.scrollIntoView({ behavior: "smooth", block: "center" });
        }
        return;
      }
      var submitButton = $('button[type="submit"]', reportForm);
      if (submitButton && !submitButton.disabled) {
        submitButton.disabled = true;
        submitButton.dataset.originalText = submitButton.textContent;
        submitButton.innerHTML = '<span class="loading-spinner"></span> Submitting…';
        
        setTimeout(function() {
          if (submitButton.disabled) {
            submitButton.disabled = false;
            submitButton.textContent = submitButton.dataset.originalText;
          }
        }, 10000);
      }
    });
  }

  function initReportMap(form) {
    var mapElement = $("#locationMap");
    if (!mapElement) return;
    if (typeof L === "undefined") {
      var mapFallback = $("#locationMapFallback");
      if (mapFallback) mapFallback.hidden = false;
      return;
    }

    var latInput = $('input[name="latitude"]', form);
    var lonInput = $('input[name="longitude"]', form);
    var addressInput = $("#id_address");
    var stateInput = $("#id_state");
    var status = $("#locationStatus");
    var detectButton = $("#detectLocation");

    var start = [22.9734, 78.6569];
    var existingLat = parseFloat(latInput && latInput.value);
    var existingLon = parseFloat(lonInput && lonInput.value);
    if (isFinite(existingLat) && isFinite(existingLon)) start = [existingLat, existingLon];

    var map = L.map(mapElement, { scrollWheelZoom: false }).setView(start, existingLat ? 15 : 5);
    L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}", {
      maxZoom: 19,
      attribution: "Tiles &copy; Esri &mdash; Source: Esri, HERE, Garmin, OpenStreetMap contributors",
    }).addTo(map);

    var marker = null;
    var geocodeAbortController = null;
    
    function applyPoint(lat, lng, zoom) {
      if (latInput) latInput.value = Number(lat).toFixed(6);
      if (lonInput) lonInput.value = Number(lng).toFixed(6);
      
      if (marker) {
        marker.setLatLng([lat, lng]);
      } else {
        marker = L.marker([lat, lng], { draggable: true }).addTo(map);
        marker.on("dragend", function () {
          var position = marker.getLatLng();
          applyPoint(position.lat, position.lng, false);
          reverseGeocode(position.lat, position.lng);
        });
      }
      
      if (zoom !== false) map.setView([lat, lng], Math.max(map.getZoom(), 15));
      if (status) {
        status.style.color = "";
        status.textContent = "Location selected: " + Number(lat).toFixed(5) + ", " + Number(lng).toFixed(5);
      }
    }

    if (isFinite(existingLat) && isFinite(existingLon)) {
      applyPoint(existingLat, existingLon, false);
    }

    map.on("click", function (event) {
      applyPoint(event.latlng.lat, event.latlng.lng, false);
      reverseGeocode(event.latlng.lat, event.latlng.lng);
    });

    function reverseGeocode(lat, lng) {
      var url = form.getAttribute("data-geocode-url");
      if (!url) return;
      
      if (geocodeAbortController) {
        geocodeAbortController.abort();
      }
      geocodeAbortController = new AbortController();
      
      if (status) {
        status.innerHTML = '<span class="loading-spinner" style="vertical-align: middle;"></span> Finding address…';
      }
      
      fetch(url + "?lat=" + encodeURIComponent(lat) + "&lon=" + encodeURIComponent(lng), {
        headers: { Accept: "application/json" },
        signal: geocodeAbortController.signal
      })
        .then(function (response) {
          if (!response.ok) throw new Error("geocode");
          return response.json();
        })
        .then(function (data) {
          if (data.address && addressInput && !addressInput.value.trim()) addressInput.value = data.address;
          if (data.state && stateInput) stateInput.value = data.state;
          if (status) {
            status.textContent =
              "✓ Location selected. " + (data.address || "Address lookup unavailable; enter a landmark manually.");
          }
        })
        .catch(function (error) {
          if (error.name === 'AbortError') return;
          if (status) status.textContent = "Location selected. Address lookup is unavailable; enter a landmark manually.";
        });
    }

    if (detectButton) {
      detectButton.addEventListener("click", function () {
        if (!navigator.geolocation) {
          if (status) status.textContent = "This browser does not offer location access. Choose a point on the map.";
          return;
        }
        
        detectButton.disabled = true;
        var originalText = detectButton.textContent;
        detectButton.innerHTML = '<span class="loading-spinner"></span> Detecting…';
        
        if (status) status.innerHTML = '<span class="loading-spinner" style="vertical-align: middle;"></span> Requesting your location…';
        
        navigator.geolocation.getCurrentPosition(
          function (position) {
            detectButton.disabled = false;
            detectButton.textContent = originalText;
            applyPoint(position.coords.latitude, position.coords.longitude, true);
            reverseGeocode(position.coords.latitude, position.coords.longitude);
          },
          function () {
            detectButton.disabled = false;
            detectButton.textContent = originalText;
            if (status) status.textContent = "Location access was denied. Choose a point on the map instead.";
          },
          { enableHighAccuracy: true, timeout: 10000, maximumAge: 30000 }
        );
      });
    }

    form.addEventListener("civic:set-location", function (event) {
      var detail = event.detail || {};
      var lat = parseFloat(detail.lat);
      var lng = parseFloat(detail.lng);
      if (!isFinite(lat) || !isFinite(lng)) return;
      applyPoint(lat, lng, true);
      if (addressInput && detail.address && !addressInput.value.trim()) addressInput.value = detail.address;
      if (stateInput && detail.state) stateInput.value = detail.state;
      if (status && detail.address) status.textContent = "Location selected: " + detail.address;
    });
  }

  function initTriagePanel(form) {
    var panel = $("#aiPanel");
    var content = $("#aiContent");
    var url = form.getAttribute("data-ai-url");
    if (!panel || !content || !url) return;

    var titleInput = $("#id_title");
    var descriptionInput = $("#id_description");
    var categoryInputs = $all('input[name="category"]', form);
    var requestNumber = 0;
    var currentAbortController = null;

    var requestSuggestion = debounce(function () {
      var title = titleInput ? titleInput.value.trim() : "";
      var description = descriptionInput ? descriptionInput.value.trim() : "";
      var selected = categoryInputs.filter(function (input) {
        return input.checked;
      })[0];
      
      if (!title && !description) {
        panel.classList.remove("is-visible");
        return;
      }
      
      var current = ++requestNumber;
      
      if (currentAbortController) {
        currentAbortController.abort();
      }
      currentAbortController = new AbortController();
      
      content.innerHTML = '<p class="small muted"><span class="loading-spinner" style="vertical-align: middle;"></span> Analyzing your report…</p>';
      panel.classList.add("is-visible");

      var params = new URLSearchParams();
      params.set("title", title);
      params.set("description", description);
      if (selected) params.set("category", selected.value);
      var latInput = $('input[name="latitude"]', form);
      var lonInput = $('input[name="longitude"]', form);
      if (latInput && latInput.value) params.set("lat", latInput.value);
      if (lonInput && lonInput.value) params.set("lon", lonInput.value);

      fetch(url + "?" + params.toString(), { 
        headers: { Accept: "application/json" },
        signal: currentAbortController.signal
      })
        .then(function (response) {
          if (!response.ok) throw new Error("suggestion unavailable");
          return response.json();
        })
        .then(function (data) {
          if (current !== requestNumber) return;
          if (data.empty) {
            panel.classList.remove("is-visible");
            return;
          }
          renderSuggestion(data);
        })
        .catch(function (error) {
          if (error.name === 'AbortError') return;
          if (current !== requestNumber) return;
          content.innerHTML = '<p class="small muted">Suggestions are unavailable right now. You can still submit the report.</p>';
        });
    }, 900);

    function renderSuggestion(data) {
      var rows = [];
      if (data.suggested_category) rows.push(["Suggested category", data.suggested_category]);
      if (data.suggested_priority) rows.push(["Suggested priority", data.suggested_priority]);
      if (data.department) rows.push(["Suggested department", data.department]);
      if (data.ai_source) rows.push(["Source", data.ai_source === "gemini" ? "AI + rules" : "Deterministic rules"]);
      
      var html = rows
        .map(function (row) {
          return '<div class="suggestion-row"><span>' + escapeText(row[0]) + "</span><strong>" + escapeText(row[1]) + "</strong></div>";
        })
        .join("");
      
      if (data.duplicates && data.duplicates.length) {
        html +=
          '<p class="duplicate">⚠ Possible nearby duplicate: #' +
          escapeText(data.duplicates[0].id) +
          ' &ldquo;' +
          escapeText(data.duplicates[0].title) +
          '&rdquo;. Staff will decide.</p>';
      }
      content.innerHTML = html;
    }

    if (titleInput) titleInput.addEventListener("input", requestSuggestion);
    if (descriptionInput) descriptionInput.addEventListener("input", requestSuggestion);
    categoryInputs.forEach(function (input) {
      input.addEventListener("change", requestSuggestion);
    });
  }

  function initQuickDraft(form) {
    var panel = $("#quickDraft");
    if (!panel) return;
    var url = panel.getAttribute("data-quick-draft-url");
    if (!url) return;
    var quickPhoto = $("#quickDraftPhoto");
    var transcriptInput = $("#quickDraftTranscript");
    var languageSelect = $("#quickDraftLanguage");
    var micButton = $("#quickDraftMic");
    var submitButton = $("#quickDraftSubmit");
    var status = $("#quickDraftStatus");
    var result = $("#quickDraftResult");
    var hazardsList = $("#quickDraftHazards");
    var duplicatesBox = $("#quickDraftDuplicates");
    var titleInput = $("#id_title");
    var descriptionInput = $("#id_description");
    var categoryInputs = $all('input[name="category"]', form);
    var latInput = $('input[name="latitude"]', form);
    var lonInput = $('input[name="longitude"]', form);
    var busy = false;

    function setStatus(message, isError) {
      if (!status) return;
      status.textContent = message || "";
      status.classList.toggle("quick-draft-error", !!isError);
    }

    function showTag(name) {
      var tag = $('[data-ai-tag="' + name + '"]', form);
      if (tag) tag.hidden = false;
    }

    function hideTag(name) {
      var tag = $('[data-ai-tag="' + name + '"]', form);
      if (tag) tag.hidden = true;
    }

    if (titleInput) titleInput.addEventListener("input", function () { hideTag("title"); });
    if (descriptionInput) descriptionInput.addEventListener("input", function () { hideTag("description"); });
    categoryInputs.forEach(function (input) {
      input.addEventListener("change", function () { hideTag("category"); });
    });

    function setBusy(isBusy) {
      if (submitButton) {
        submitButton.disabled = isBusy;
        submitButton.textContent = isBusy ? "Creating draft…" : "Create draft";
      }
    }

    function renderExtras(data) {
      var hazards = (data.draft && data.draft.hazards) || [];
      if (hazardsList) {
        hazardsList.innerHTML = "";
        if (hazards.length) {
          hazards.forEach(function (hazard) {
            var item = document.createElement("li");
            var tag = document.createElement("span");
            tag.className = "ai-suggested-tag";
            tag.textContent = "AI suggested";
            item.appendChild(tag);
            item.appendChild(document.createTextNode(" " + hazard));
            hazardsList.appendChild(item);
          });
          hazardsList.hidden = false;
        } else {
          hazardsList.hidden = true;
        }
      }
      if (duplicatesBox) {
        duplicatesBox.innerHTML = "";
        var duplicates = data.duplicates || [];
        if (duplicates.length) {
          var note = document.createElement("p");
          note.className = "duplicate";
          note.textContent =
            "Possible nearby duplicate: #" + duplicates[0].id + " “" +
            duplicates[0].title + "” (" + duplicates[0].status + "). Staff will decide.";
          duplicatesBox.appendChild(note);
        }
      }
      if (result) result.hidden = false;
    }

    function applyDraft(data) {
      var draft = data.draft || {};
      var check = data.image_check || "none";
      if (check === "error" || data.retry) {
        setStatus(
          (data.message || "AI could not check the photo right now. Your draft and photo were kept. Please try again.") +
            ' Press "Create draft" to try again.',
          true
        );
        if (result) result.hidden = true;
        return;
      }
      if (check === "mismatch" || check === "unclear") {
        setStatus(
          data.message || "That photo does not show a public infrastructure problem. Please choose another photo.",
          true
        );
        if (result) result.hidden = true;
        return;
      }
      if (!draft.title && !draft.description && !draft.category) {
        setStatus(data.message || "AI is not available. Please fill in the form.", true);
        if (result) result.hidden = true;
        return;
      }
      var hasTyped =
        (titleInput && titleInput.value.trim()) ||
        (descriptionInput && descriptionInput.value.trim());
      if (hasTyped && !window.confirm("Applying this AI draft will replace the text you have already typed. Continue?")) {
        setStatus("Draft not applied. Your text was kept.");
        return;
      }
      if (titleInput && draft.title) {
        titleInput.value = draft.title;
        showTag("title");
      }
      if (descriptionInput && draft.description) {
        descriptionInput.value = draft.description;
        showTag("description");
      }
      if (draft.category) {
        var matched = false;
        categoryInputs.forEach(function (input) {
          if (input.value === draft.category) {
            input.checked = true;
            matched = true;
          }
        });
        if (matched) showTag("category");
      }
      if (data.location && data.location.lat !== null && data.location.lng !== null) {
        form.dispatchEvent(new CustomEvent("civic:set-location", { detail: data.location }));
      }
      renderExtras(data);
      if (typeof saveFormDraftNow === "function") saveFormDraftNow();
      setStatus(data.message || "Draft ready. Please check everything before you submit.");
    }

    function sendDraft() {
      if (busy) return;
      var files = quickPhoto && quickPhoto.files
        ? Array.prototype.slice.call(quickPhoto.files)
        : [];
      var transcript = transcriptInput ? transcriptInput.value.trim() : "";
      if (!files.length && !transcript) {
        setStatus("Add a photo or a short note first.", true);
        return;
      }
      if (transcript.length > 1500) {
        setStatus("Keep the note under 1,500 characters.", true);
        return;
      }
      var payload = new FormData();
      payload.append("transcript", transcript);
      if (languageSelect) payload.append("lang", languageSelect.value);
      files.forEach(function (file) { payload.append("images", file); });
      if (latInput && latInput.value && lonInput && lonInput.value) {
        payload.append("lat", latInput.value);
        payload.append("lng", lonInput.value);
      }
      busy = true;
      setBusy(true);
      setStatus("Creating draft…");
      fetch(url, {
        method: "POST",
        body: payload,
        credentials: "same-origin",
        headers: { "X-CSRFToken": csrfToken(), Accept: "application/json" }
      })
        .then(function (response) {
          return response.json().catch(function () { return {}; }).then(function (body) {
            if (!response.ok || !body.success) {
              throw new Error(body.error || "Quick draft is unavailable right now. Please fill in the form.");
            }
            return body;
          });
        })
        .then(function (body) {
          applyDraft(body);
        })
        .catch(function (error) {
          setStatus(error.message || "Quick draft is unavailable right now. Please fill in the form.", true);
        })
        .then(function () {
          busy = false;
          setBusy(false);
        });
    }

    if (submitButton) submitButton.addEventListener("click", sendDraft);
    if (quickPhoto) {
      quickPhoto.addEventListener("change", function () {
        if (quickPhoto.files && quickPhoto.files.length) sendDraft();
      });
    }

    var SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (SpeechRecognition && micButton && transcriptInput) {
      micButton.hidden = false;
      var locales = {
        en: "en-IN", hi: "hi-IN", bn: "bn-IN", ta: "ta-IN", te: "te-IN",
        mr: "mr-IN", gu: "gu-IN", kn: "kn-IN", pa: "pa-IN"
      };
      var recognition = null;
      var listening = false;
      var baseText = "";
      micButton.addEventListener("click", function () {
        if (listening) {
          listening = false;
          micButton.textContent = "Start microphone";
          if (recognition) {
            try { recognition.stop(); } catch (e) { /* already stopped */ }
          }
          return;
        }
        try {
          recognition = new SpeechRecognition();
          recognition.lang = locales[languageSelect ? languageSelect.value : "en"] || "en-IN";
          recognition.interimResults = true;
          recognition.continuous = false;
          baseText = transcriptInput.value.trim();
          recognition.onstart = function () {
            listening = true;
            micButton.textContent = "Stop microphone";
            setStatus("Listening…");
          };
          recognition.onresult = function (event) {
            var finalText = "";
            var interimText = "";
            for (var i = 0; i < event.results.length; i++) {
              var piece = (event.results[i][0] && event.results[i][0].transcript) || "";
              if (event.results[i].isFinal) finalText += piece;
              else interimText += piece;
            }
            var combined = [baseText, finalText.trim(), interimText.trim()].filter(Boolean).join(" ");
            transcriptInput.value = combined.slice(0, 1500);
          };
          recognition.onerror = function () {
            listening = false;
            micButton.textContent = "Start microphone";
            setStatus("Microphone input is unavailable. Please type your note instead.", true);
          };
          recognition.onend = function () {
            listening = false;
            micButton.textContent = "Start microphone";
            if (status && status.textContent === "Listening…") setStatus("");
          };
          recognition.start();
        } catch (e) {
          listening = false;
          micButton.textContent = "Start microphone";
          setStatus("Microphone input is unavailable. Please type your note instead.", true);
        }
      });
    }
  }

  var suggestAssignee = $("#suggestAssignee");
  
  if (suggestAssignee) {
    suggestAssignee.addEventListener("click", function () {
      var output = $("#suggestOut");
      var url = suggestAssignee.getAttribute("data-url");
      if (!output || !url) return;
      
      suggestAssignee.disabled = true;
      var originalText = suggestAssignee.textContent;
      suggestAssignee.innerHTML = '<span class="loading-spinner"></span> Loading…';
      
      output.innerHTML = '<p class="small muted"><span class="loading-spinner" style="vertical-align: middle;"></span> Finding available officers…</p>';
      
      fetch(url, { headers: { Accept: "application/json" } })
        .then(function (response) {
          if (!response.ok) throw new Error("unavailable");
          return response.json();
        })
        .then(function (data) {
          suggestAssignee.disabled = false;
          suggestAssignee.textContent = originalText;
          
          if (!data.officers || !data.officers.length) {
            output.textContent =
              data.reason || "No eligible officers found for this state and department.";
            return;
          }
          
          output.innerHTML = data.officers
            .map(function (officer) {
              return (
                '<div class="suggestion-row"><span>ID ' +
                escapeText(officer.id) +
                " · " +
                escapeText(officer.username) +
                "</span><strong>" +
                escapeText(officer.load) +
                " open</strong></div>"
              );
            })
            .join("");
        })
        .catch(function () {
          suggestAssignee.disabled = false;
          suggestAssignee.textContent = originalText;
          output.textContent = "Could not load suggestions.";
        });
    });
  }

  var checkAll = $("#checkAll");
  
  if (checkAll) {
    var bulkBar = $("#bulkBar");
    var bulkCount = $("#bulkCount");
    
    function refreshSelection() {
      var checked = $all(".rowcheck:checked");
      var total = $all(".rowcheck").length;
      if (bulkBar) bulkBar.hidden = checked.length === 0;
      if (bulkCount) bulkCount.textContent = checked.length + " selected";
      if (checkAll) {
        checkAll.checked = checked.length > 0 && checked.length === total;
        checkAll.indeterminate = checked.length > 0 && checked.length < total;
      }
    }
    
    checkAll.addEventListener("change", function () {
      $all(".rowcheck").forEach(function (checkbox) {
        checkbox.checked = checkAll.checked;
      });
      refreshSelection();
    });
    
    $all(".rowcheck").forEach(function (checkbox) {
      checkbox.addEventListener("change", refreshSelection);
    });
    
    refreshSelection();
  }

  var dashboardMap = $("#dashboardMap");
  
  if (dashboardMap && typeof L === "undefined") {
    dashboardMap.insertAdjacentHTML(
      "afterend",
      '<div class="map-status">The staff map could not load. The table remains fully usable.</div>'
    );
  }

  if (dashboardMap && typeof L !== "undefined") {
    var dashboard = L.map(dashboardMap, { scrollWheelZoom: false }).setView([22.9734, 78.6569], 5);
    L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}", {
      maxZoom: 19,
      attribution: "Tiles &copy; Esri &mdash; Source: Esri, HERE, Garmin, OpenStreetMap contributors",
    }).addTo(dashboard);
    
    var dashboardUrl = dashboardMap.getAttribute("data-url");
    var dashboardPoints = [];
    
    fetch(dashboardUrl + window.location.search, { headers: { Accept: "application/json" } })
      .then(function (response) {
        if (!response.ok) throw new Error("map unavailable");
        return response.json();
      })
      .then(function (data) {
        dashboardPoints = data.reports || [];
        dashboardPoints.forEach(function (point) {
          L.circleMarker([point.lat, point.lng], {
            radius: 7,
            weight: 2,
            color: statusColor(point.status),
            fillColor: statusColor(point.status),
            fillOpacity: 0.72,
          })
            .addTo(dashboard)
            .bindPopup(
              "<strong>#" +
                escapeText(point.id) +
                " " +
                escapeText(point.title) +
                "</strong><br>" +
                escapeText(point.category_label) +
                " · " +
                escapeText(point.status_label) +
                '<br><a href="/reports/' +
                encodeURIComponent(point.id) +
                '/">Open report</a>'
            );
        });
        
        if (dashboardPoints.length) {
          dashboard.fitBounds(
            dashboardPoints.map(function (point) {
              return [point.lat, point.lng];
            }),
            { padding: [24, 24], maxZoom: 11 }
          );
        }
      })
      .catch(function () {
        dashboardMap.insertAdjacentHTML(
          "afterend",
          '<div class="map-status">The staff map could not load. The table remains fully usable.</div>'
        );
      });
  }

  var pulseMap = $("#pulseMap");
  
  if (pulseMap) {
    var pointsNode = $("#pulse-points");
    var points = [];
    
    try {
      points = pointsNode ? JSON.parse(pointsNode.textContent) : [];
    } catch (error) {
      points = [];
    }
    
    var mapStatus = $("#mapStatus");
    
    if (typeof L === "undefined") {
      if (mapStatus) mapStatus.textContent = "The map library did not load. Use the report list below.";
    } else {
      var pulse = L.map(pulseMap, { scrollWheelZoom: false }).setView([22.9734, 78.6569], 5);
      L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}", {
        maxZoom: 19,
        attribution: "Tiles &copy; Esri &mdash; Source: Esri, HERE, Garmin, OpenStreetMap contributors",
      }).addTo(pulse);

      if (!points.length) {
        if (mapStatus) mapStatus.textContent = "No public reports have map coordinates in this view.";
      } else {
        var cluster = typeof L.markerClusterGroup === "function" ? L.markerClusterGroup({ maxClusterRadius: 46 }) : null;
        
        points.forEach(function (point) {
          var marker = L.circleMarker([point.lat, point.lng], {
            radius: 7,
            weight: 2,
            color: statusColor(point.status),
            fillColor: statusColor(point.status),
            fillOpacity: 0.75,
          });
          
          marker.bindPopup(
            "<strong>" +
              escapeText(point.title) +
              "</strong><br>" +
              escapeText(point.category_label) +
              " · " +
              escapeText(point.status_label) +
              (point.state ? "<br>" + escapeText(point.state) : "") +
              "<br><span>Coarse location · " +
              escapeText(point.created) +
              "</span>"
          );
          
          if (cluster) cluster.addLayer(marker);
          else marker.addTo(pulse);
        });
        
        if (cluster) pulse.addLayer(cluster);
        
        pulse.fitBounds(
          points.map(function (point) {
            return [point.lat, point.lng];
          }),
          { padding: [25, 25], maxZoom: 11 }
        );
        
        if (mapStatus) {
          var totalReports = Number(pulseMap.getAttribute("data-total-reports")) || points.length;
          mapStatus.textContent =
            points.length +
            " of " +
            totalReports +
            " public report" +
            (totalReports === 1 ? "" : "s") +
            " mapped" +
            (totalReports > points.length ? " (unmapped reports appear in the list below)" : "") +
            ". Markers group as you zoom out.";
        }
      }
    }
  }

  function statusColor(status) {
    return (
      {
        reported: "#33607d",
        acknowledged: "#a5691a",
        assigned: "#a5691a",
        progress: "#8c4a2f",
        resolved: "#226047",
        confirmed: "#0d4f46",
        reopened: "#9d352e",
      }[status] || "#66727f"
    );
  }

  var equityMap = $("#equityMap");

  if (equityMap) {
    var equityCellsNode = $("#equity-cells");
    var equityCells = [];

    try {
      equityCells = equityCellsNode ? JSON.parse(equityCellsNode.textContent) : [];
    } catch (error) {
      equityCells = [];
    }

    var equityMapStatus = $("#equityMapStatus");
    var equityColors = {
      slower: "#D55E00",
      faster: "#0072B2",
      no_clear: "#999999",
    };

    if (typeof L === "undefined") {
      if (equityMapStatus) {
        equityMapStatus.textContent = "The map library did not load. Use the area table below.";
      }
    } else {
      var equityLayer = L.map(equityMap, { scrollWheelZoom: false }).setView([22.9734, 78.6569], 5);
      L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}", {
        maxZoom: 19,
        attribution: "Tiles &copy; Esri &mdash; Source: Esri, HERE, Garmin, OpenStreetMap contributors",
      }).addTo(equityLayer);

      if (!equityCells.length) {
        if (equityMapStatus) {
          equityMapStatus.textContent = "No evaluated grid cells to map yet.";
        }
      } else {
        var equityBounds = [];
        var plotted = 0;

        equityCells.forEach(function (cell) {
          var lat = Number(cell.cell_lat);
          var lng = Number(cell.cell_lng);
          if (!isFinite(lat) || !isFinite(lng)) return;
          var color = equityColors[cell.label] || "#999999";
          var cellBounds = [[lat, lng], [lat + 0.05, lng + 0.05]];
          var rectangle = L.rectangle(cellBounds, {
            color: color,
            weight: 1,
            fillColor: color,
            fillOpacity: 0.45,
          });
          var tooltip = document.createElement("span");
          tooltip.textContent =
            String(cell.label_display || cell.label) +
            " - " +
            String(cell.n_reports) +
            " reports, ratio " +
            Number(cell.ratio).toFixed(2);
          rectangle.bindTooltip(tooltip, { sticky: true });
          rectangle.addTo(equityLayer);
          equityBounds.push(cellBounds);
          plotted += 1;
        });

        if (equityBounds.length) {
          equityLayer.fitBounds(equityBounds, { padding: [20, 20], maxZoom: 10 });
        }
        if (equityMapStatus) {
          equityMapStatus.textContent =
            plotted +
            " evaluated grid cell" +
            (plotted === 1 ? "" : "s") +
            " shown. Labels and report counts are listed in the table below.";
        }
      }
    }
  }

  var previewDialog = $("#reportPreview");
  
  if (previewDialog) {
    var previewRequest = 0;

    function closePreview() {
      if (typeof previewDialog.close === "function") previewDialog.close();
    }
    
    $all("[data-close-preview]", previewDialog).forEach(function (button) {
      button.addEventListener("click", closePreview);
    });
    
    previewDialog.addEventListener("click", function (event) {
      if (event.target === previewDialog) closePreview();
    });
    
    document.addEventListener("keydown", function(event) {
      if (event.key === "Escape" && previewDialog.open) {
        closePreview();
      }
    });

    document.addEventListener("click", function (event) {
      var trigger = event.target.closest("[data-preview-id]");
      if (!trigger) return;
      event.preventDefault();
      
      var url = trigger.getAttribute("data-preview-url");
      if (!url) return;
      
      var title = $("#previewTitle");
      var meta = $("#previewMeta");
      var body = $("#previewText");
      var image = $("#previewImage");
      var privacyNote = $("#previewPrivacyNote");
      var requestId = ++previewRequest;
      
      if (title) title.innerHTML = '<span class="loading-spinner" style="vertical-align: middle;"></span> Loading…';
      if (meta) meta.textContent = "";
      if (body) body.textContent = "";
      if (image) {
        image.hidden = true;
        image.removeAttribute("src");
        image.alt = "";
      }
      if (privacyNote) privacyNote.hidden = true;
      
      if (typeof previewDialog.showModal === "function") previewDialog.showModal();
      else previewDialog.setAttribute("open", "");

      fetch(url, { headers: { Accept: "application/json" } })
        .then(function (response) {
          if (!response.ok) throw new Error("not public");
          return response.json();
        })
        .then(function (data) {
          if (requestId !== previewRequest) return;
          if (title) title.textContent = data.title || "Report";
          if (meta) {
            meta.textContent =
              (data.category_label || "Uncategorised") +
              " · " +
              (data.status_label || "") +
              (data.state ? " · " + data.state : "");
          }
          if (image && data.image) {
            image.src = data.image;
            image.alt = "Blurred public photo for report #" + (data.id || "") + ": " + (data.title || "");
            image.hidden = false;
            if (privacyNote) privacyNote.hidden = false;
          }
          if (body) {
            body.textContent =
              "Filed " +
              (data.created || "unknown") +
              ". " +
              (data.has_resolution ? "A resolution has been recorded." : "No resolution has been recorded yet.") +
              " Reporter identity and exact coordinates are not part of this preview.";
          }
        })
        .catch(function () {
          if (requestId !== previewRequest) return;
          if (title) title.textContent = "Preview unavailable";
          if (body) body.textContent = "This report is not available as a public preview.";
        });
    });
  }

  $all('a[href^="#"]').forEach(function(link) {
    link.addEventListener("click", function(event) {
      var targetId = link.getAttribute("href");
      if (targetId === "#") return;
      
      var target = $(targetId);
      if (target) {
        event.preventDefault();
        var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        target.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" });
        if (!target.hasAttribute("tabindex") && !/^(A|BUTTON|INPUT|SELECT|TEXTAREA)$/.test(target.tagName)) {
          target.setAttribute("tabindex", "-1");
        }
        target.focus({ preventScroll: true });
      }
    });
  });

  function validationGroup(field) {
    if (field.type === "radio" && field.name) {
      return $all('input[type="radio"][name="' + CSS.escape(field.name) + '"]');
    }
    return [field];
  }

  function validationHost(field) {
    if (field.type === "radio") {
      return field.closest(".form-row") || field.parentNode;
    }
    return field.parentNode;
  }

  $all("input[required], textarea[required], select[required]").forEach(function(field) {
    field.addEventListener("invalid", function(event) {
      event.preventDefault();
      var group = validationGroup(field);
      var host = validationHost(field);
      group.forEach(function (member) {
        member.setAttribute("aria-invalid", "true");
      });

      /* A radio group is one answer: show its error once, not once per option. */
      if (!host || host.querySelector(".field-error")) return;
      var error = document.createElement("p");
      error.className = "field-error errorlist";
      error.style.marginTop = "6px";
      error.textContent = field.validationMessage;
      host.appendChild(error);
    });

    function clearValidationError() {
      var group = validationGroup(field);
      var stillInvalid = group.some(function (member) {
        return !member.validity.valid;
      });
      if (stillInvalid) return;
      group.forEach(function (member) {
        member.removeAttribute("aria-invalid");
      });
      var host = validationHost(field);
      var error = host ? host.querySelector(".field-error") : null;
      if (error) error.remove();
    }

    field.addEventListener("input", clearValidationError);
    field.addEventListener("change", clearValidationError);
  });

  $all(".data-table tbody tr").forEach(function(row) {
    var link = $("a", row);
    if (link) {
      row.setAttribute("tabindex", "0");
      row.style.cursor = "pointer";
      
      row.addEventListener("click", function(event) {
        if (event.target.closest("a, button, input, select, textarea, label")) return;
        link.click();
      });
      
      row.addEventListener("keydown", function(event) {
        /* Keys pressed inside a row control belong to that control. */
        if (event.target !== row) return;
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          link.click();
        }
      });
    }
  });

  document.addEventListener("keydown", function(event) {
    if (event.key === "Tab") {
      document.body.classList.add("user-is-tabbing");
    }
  });
  
  document.addEventListener("mousedown", function() {
    document.body.classList.remove("user-is-tabbing");
  });

  if (reportForm && reportForm.hasAttribute("data-draft")) {
    var draftKey = "civicconnect-draft";
    
    function saveDraft() {
      var draft = {
        title: titleInput ? titleInput.value : "",
        description: descriptionInput ? descriptionInput.value : "",
        address: addressInput ? addressInput.value : "",
        timestamp: Date.now()
      };
      
      try {
        sessionStorage.setItem(draftKey, JSON.stringify(draft));
      } catch (e) {
      }
    }
    
    function loadDraft() {
      try {
        var saved = sessionStorage.getItem(draftKey);
        if (saved) {
          var draft = JSON.parse(saved);
          var age = Date.now() - (draft.timestamp || 0);
          
          if (age < 3600000 && (!titleInput.value && !descriptionInput.value)) {
            if (confirm("You have an unsaved draft from earlier. Would you like to restore it?")) {
              if (titleInput && draft.title) titleInput.value = draft.title;
              if (descriptionInput && draft.description) descriptionInput.value = draft.description;
              if (addressInput && draft.address) addressInput.value = draft.address;
            }
            sessionStorage.removeItem(draftKey);
          }
        }
      } catch (e) {
      }
    }
    
    var titleInput = $("#id_title");
    var descriptionInput = $("#id_description");
    var addressInput = $("#id_address");
    
    if (titleInput && descriptionInput) {
      saveFormDraftNow = saveDraft;
      loadDraft();
      
      var saveDraftDebounced = debounce(saveDraft, 2000);
      titleInput.addEventListener("input", saveDraftDebounced);
      descriptionInput.addEventListener("input", saveDraftDebounced);
      if (addressInput) addressInput.addEventListener("input", saveDraftDebounced);
      
      reportForm.addEventListener("submit", function() {
        sessionStorage.removeItem(draftKey);
      });
    }
  }

  (function () {
    var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    var canObserve = "IntersectionObserver" in window;

    /* Numbers that rise to their final value (integers, decimals, suffixes). */
    function startCounters() {
      if (reduceMotion) return;
      var counters = $all(".hero-stat strong, .impact-metric strong");
      var pending = [];

      counters.forEach(function (element) {
        if (element.dataset.counted) return;
        var raw = element.textContent.trim();
        var match = /^([\d.,]+)(.*)$/.exec(raw);
        if (!match) return;
        var digits = match[1].replace(/,/g, "");
        var value = parseFloat(digits);
        if (!isFinite(value)) return;
        var decimals = digits.indexOf(".") === -1 ? 0 : (digits.split(".")[1] || "").length;
        var target = { el: element, value: value, suffix: match[2] || "", decimals: decimals };
        element.dataset.counted = "pending";
        pending.push(target);
      });

      if (!pending.length) return;

      function run(target) {
        if (target.el.dataset.counted === "done") return;
        target.el.dataset.counted = "done";
        if (target.value <= 0) {
          target.el.textContent = (0).toLocaleString(undefined, {
            minimumFractionDigits: target.decimals,
            maximumFractionDigits: target.decimals
          }) + target.suffix;
          return;
        }
        animateValue(target.el, 0, target.value, 1300, {
          decimals: target.decimals,
          suffix: target.suffix
        });
      }

      if (!canObserve) {
        pending.forEach(run);
        return;
      }

      var counterObserver = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          var target = pending.find(function (item) { return item.el === entry.target; });
          if (target) run(target);
          counterObserver.unobserve(entry.target);
        });
      }, { threshold: 0.4 });

      pending.forEach(function (target) {
        counterObserver.observe(target.el);
      });
    }

    startCounters();

    if (reduceMotion) {
      $all(".reveal, .rl").forEach(function (element) {
        element.classList.add("is-in");
      });
      return;
    }

    var toObserve = [];

    function register(element) {
      if (toObserve.indexOf(element) !== -1) return;
      toObserve.push(element);
    }

    /* Split a heading on its <br> breaks into masked lines. */
    function splitLines(element) {
      if (element.dataset.lines === "done") return;
      var lines = [[]];
      Array.prototype.forEach.call(element.childNodes, function (node) {
        if (node.nodeType === 1 && node.tagName === "BR") {
          lines.push([]);
        } else {
          lines[lines.length - 1].push(node);
        }
      });

      var hasContent = lines.some(function (nodes) {
        return nodes.some(function (node) {
          return node.nodeType === 1 || String(node.nodeValue || "").trim() !== "";
        });
      });
      if (!hasContent) return;

      var fragment = document.createDocumentFragment();
      var lineIndex = 0;
      lines.forEach(function (nodes) {
        var meaningful = nodes.some(function (node) {
          return node.nodeType === 1 || String(node.nodeValue || "").trim() !== "";
        });
        if (!meaningful) return;
        var line = document.createElement("span");
        line.className = "rl-line";
        var inner = document.createElement("span");
        inner.className = "rl-in";
        inner.style.setProperty("--i", lineIndex);
        nodes.forEach(function (node) {
          inner.appendChild(node.cloneNode(true));
        });
        line.appendChild(inner);
        fragment.appendChild(line);
        lineIndex += 1;
      });

      element.textContent = "";
      element.appendChild(fragment);
      element.classList.add("rl");
      element.dataset.lines = "done";
    }

    if (!canObserve) {
      return;
    }

    /* Reading-order reveal inside copy columns: label, heading lines, text, link. */
    $all(".section-copy, .pulse-copy").forEach(function (group) {
      Array.prototype.forEach.call(group.children, function (child, index) {
        child.style.setProperty("--i", index);
        if (child.tagName === "H2" || child.tagName === "H3") {
          splitLines(child);
          child.style.setProperty("--d", (index * 70) + "ms");
          register(child);
        } else {
          child.classList.add("reveal");
          register(child);
        }
      });
    });

    /* Grouped cards rise in a soft wave. */
    [".steps", ".issue-grid", ".voices-grid", ".impact-panel"].forEach(function (selector) {
      $all(selector).forEach(function (group) {
        Array.prototype.forEach.call(group.children, function (child, index) {
          child.style.setProperty("--i", index);
        });
      });
    });

    $all(".section-head, .steps .step, .issue-card, .showcase-card, .impact-metric, .voice-card, .cta-band").forEach(function (element) {
      if (element.classList.contains("reveal")) return;
      element.classList.add("reveal");
      register(element);
    });

    if (!toObserve.length) return;

    var observer = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          /* Also reveal items already scrolled past (anchor jumps, fast flicks). */
          var skipped = !entry.isIntersecting && entry.boundingClientRect.top < 0;
          if (!entry.isIntersecting && !skipped) return;
          entry.target.classList.add("is-in");
          observer.unobserve(entry.target);
        });
      },
      { rootMargin: "0px 0px -6% 0px", threshold: 0.06 }
    );

    toObserve.forEach(function (element) {
      observer.observe(element);
    });
  })();


  window.addEventListener("beforeprint", function() {
    $all("details").forEach(function(detail) {
      detail.setAttribute("open", "");
    });
  });
})();


(function () {
  function all(selector, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(selector));
  }

  all("form[data-role-form]").forEach(function (form) {
    var role = form.querySelector('[name="role"]');
    var scope = form.querySelector("[data-scope-fields]");
    if (!role || !scope) return;
    function sync() {
      var hidden = role.value === "superadmin";
      scope.hidden = hidden;
      scope.style.display = hidden ? "none" : "";
    }
    role.addEventListener("change", sync);
    sync();
  });

  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || !form.matches || !form.matches("form[data-confirm]")) return;
    var message = form.getAttribute("data-confirm") || "Are you sure?";
    if (!window.confirm(message)) {
      event.preventDefault();
    }
  });
})();

(function () {
  function byId(id) {
    return document.getElementById(id);
  }

  function csrfValue() {
    var input = document.querySelector('input[name="csrfmiddlewaretoken"]');
    return input ? input.value : "";
  }

  function parseJson(response) {
    return response.json().catch(function () {
      return {};
    });
  }

  var panel = byId("copilotPanel");
  if (panel) {
    var statusNode = byId("copilotStatus");
    var draftLabel = byId("copilotDraftLabel");
    var sourceTag = byId("copilotSourceTag");
    var summaryBox = byId("copilotSummaryBox");
    var summaryList = byId("copilotSummaryList");
    var commentBox = byId("commentText");
    var commentDraftId = byId("copilotCommentDraftId");
    var noteBox = byId("statusNote");
    var statusDraftId = byId("copilotStatusDraftId");
    var buttons = [
      { node: byId("copilotSummaryBtn"), kind: "summary" },
      { node: byId("copilotReplyBtn"), kind: "reply" },
      { node: byId("copilotResolutionBtn"), kind: "resolution_note" }
    ].filter(function (item) {
      return item.node;
    });
    var busy = false;

    function setStatus(message) {
      if (statusNode) statusNode.textContent = message || "";
    }

    function showLabel(source) {
      if (!draftLabel) return;
      draftLabel.hidden = false;
      if (sourceTag) {
        sourceTag.textContent = source === "template" ? "Template" : "Language model";
      }
    }

    function renderSummary(data) {
      if (!summaryBox || !summaryList) return;
      var bullets = Array.isArray(data.bullets) ? data.bullets : [];
      if (!bullets.length && typeof data.text === "string") {
        bullets = data.text.split(/\r?\n/).map(function (line) {
          return line.replace(/^\s*[-\u2022*]\s*/, "").trim();
        }).filter(function (line) {
          return line.length > 0;
        });
      }
      while (summaryList.firstChild) summaryList.removeChild(summaryList.firstChild);
      bullets.forEach(function (bullet) {
        var item = document.createElement("li");
        item.textContent = String(bullet);
        summaryList.appendChild(item);
      });
      summaryBox.hidden = false;
      summaryBox.open = true;
    }

    function insertInto(target, hiddenId, text, draftId) {
      if (!target) return false;
      target.value = text;
      target.dispatchEvent(new Event("input", { bubbles: true }));
      if (hiddenId) hiddenId.value = String(draftId || "");
      target.focus();
      if (typeof target.scrollIntoView === "function") {
        target.scrollIntoView({ block: "center", behavior: "smooth" });
      }
      return true;
    }

    buttons.forEach(function (button) {
      button.node.addEventListener("click", function () {
        if (busy) return;
        var url = button.node.getAttribute("data-url");
        if (!url) return;
        busy = true;
        button.node.disabled = true;
        setStatus("Generating draft...");
        fetch(url, {
          method: "POST",
          credentials: "same-origin",
          headers: {
            Accept: "application/json",
            "X-CSRFToken": csrfValue()
          }
        })
          .then(function (response) {
            return parseJson(response).then(function (data) {
              return { ok: response.ok, data: data };
            });
          })
          .then(function (result) {
            var data = result.data || {};
            if (!result.ok || !data.success) {
              setStatus(data.error || "Copilot is unavailable right now. Try again later.");
              return;
            }
            showLabel(data.source);
            if (button.kind === "summary" || data.kind === "summary") {
              renderSummary(data);
              setStatus("Summary ready. Review it before acting.");
            } else if (button.kind === "reply" || data.kind === "reply") {
              if (insertInto(commentBox, commentDraftId, data.text || "", data.draft_id)) {
                setStatus("Reply draft inserted into the comment box. Review and submit it yourself.");
              } else {
                setStatus("Copy the draft below; no comment box is available on this page.");
              }
            } else if (insertInto(noteBox, statusDraftId, data.text || "", data.draft_id)) {
              setStatus("Resolution note inserted above. Review and submit it yourself.");
            } else {
              setStatus("Copy the draft below; no resolution note box is available on this page.");
            }
          })
          .catch(function () {
            setStatus("Copilot is unavailable right now. Try again later.");
          })
          .finally(function () {
            busy = false;
            button.node.disabled = false;
          });
      });
    });
  }

  var routePanel = byId("routePlanner");
  if (routePanel) {
    var planButton = byId("planRouteBtn");
    var routeStatus = byId("routeStatus");
    var routeList = byId("routeList");
    var routeLinkWrap = byId("routeLinkWrap");
    var routeLink = byId("routeMapsLink");
    var routeUrl = routePanel.getAttribute("data-url");

    function routeMessage(message) {
      if (routeStatus) routeStatus.textContent = message || "";
    }

    function formatDistance(metres) {
      var value = Number(metres) || 0;
      if (value >= 1000) return (value / 1000).toFixed(1) + " km";
      return Math.round(value) + " m";
    }

    function renderRoute(data) {
      if (!routeList) return;
      while (routeList.firstChild) routeList.removeChild(routeList.firstChild);
      var stops = Array.isArray(data.route) ? data.route : [];
      stops.forEach(function (stop) {
        var item = document.createElement("li");
        var title = "#" + String(stop.id) + " " + String(stop.title || "");
        var meta = String(stop.category_display || stop.category || "");
        if (stop.priority_display) meta += " \u00b7 " + String(stop.priority_display) + " priority";
        if (stop.status_display) meta += " \u00b7 " + String(stop.status_display);
        if (stop.is_overdue) meta += " \u00b7 Overdue";
        if (stop.is_critical && !stop.is_overdue) meta += " \u00b7 Critical";
        meta += " \u00b7 " + formatDistance(stop.distance_m) + " from previous stop";
        item.textContent = title + " \u2014 " + meta;
        routeList.appendChild(item);
      });
      routeList.hidden = stops.length === 0;
      if (routeLinkWrap && routeLink) {
        var mapsUrl = String(data.maps_url || "");
        if (mapsUrl.indexOf("https://www.google.com/maps/") === 0) {
          routeLink.href = mapsUrl;
          routeLink.textContent = "Open in Google Maps (" + formatDistance(data.total_distance_m) + ")";
          routeLinkWrap.hidden = false;
        } else {
          routeLink.removeAttribute("href");
          routeLinkWrap.hidden = true;
        }
      }
    }

    if (planButton && routeUrl) {
      planButton.addEventListener("click", function () {
        planButton.disabled = true;
        routeMessage("Planning route...");
        fetch(routeUrl, {
          credentials: "same-origin",
          headers: { Accept: "application/json" }
        })
          .then(function (response) {
            return parseJson(response).then(function (data) {
              return { ok: response.ok, data: data };
            });
          })
          .then(function (result) {
            var data = result.data || {};
            if (!result.ok || !data.success) {
              routeMessage(data.error || "Route planning is unavailable right now.");
              return;
            }
            var stops = Array.isArray(data.route) ? data.route : [];
            if (!stops.length) {
              if (routeList) routeList.hidden = true;
              if (routeLinkWrap) routeLinkWrap.hidden = true;
              routeMessage("No open assigned reports with map coordinates yet.");
              return;
            }
            renderRoute(data);
            routeMessage(
              stops.length + (stops.length === 1 ? " stop" : " stops") +
              " ordered, about " + formatDistance(data.total_distance_m) + " total."
            );
          })
          .catch(function () {
            routeMessage("Route planning is unavailable right now.");
          })
          .finally(function () {
            planButton.disabled = false;
          });
      });
    }
  }
})();

(function () {
  "use strict";

  var panel = document.getElementById("pulseAnalyst");
  if (!panel) return;
  var form = document.getElementById("analystForm");
  var input = document.getElementById("analystQuestion");
  var submitButton = form ? form.querySelector('button[type="submit"]') : null;
  var statusNode = document.getElementById("analystStatus");
  var resultNode = document.getElementById("analystResult");
  var answerNode = document.getElementById("analystAnswer");
  var chartNode = document.getElementById("analystChart");
  var tableNode = document.getElementById("analystTable");
  var metaNode = document.getElementById("analystMeta");
  var url = panel.getAttribute("data-analyst-url") || "/api/analyst/";
  var busy = false;

  function csrfValue() {
    var token = document.querySelector('input[name="csrfmiddlewaretoken"]');
    return token ? token.value : "";
  }

  function setStatus(message) {
    if (statusNode) statusNode.textContent = message || "";
  }

  function clearNode(node) {
    if (!node) return;
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function parseJson(response) {
    return response.json().catch(function () {
      return { success: false, error: "The analyst returned an unexpected response." };
    });
  }

  function formatValue(value, unit) {
    var number = Number(value);
    var text = Number.isFinite(number) ? String(number) : String(value);
    if (!unit) return text;
    if (unit === "%") return text + "%";
    return text + " " + unit;
  }

  function renderChart(chart) {
    clearNode(chartNode);
    clearNode(tableNode);
    if (!chartNode || !chart || !Array.isArray(chart.labels) || !Array.isArray(chart.values)) {
      return;
    }
    var labels = chart.labels.map(function (label) { return String(label); });
    var values = chart.values.map(function (value) { return Number(value) || 0; });
    var unit = String(chart.unit || "");
    if (!labels.length || !values.length) return;

    chartNode.setAttribute(
      "aria-label",
      "Chart of " + labels.length + " values from public aggregate data"
    );

    var svgNs = "http://www.w3.org/2000/svg";
    var width = 640;
    var height = 240;
    var left = 44;
    var right = 16;
    var top = 18;
    var bottom = 58;
    var plotWidth = width - left - right;
    var plotHeight = height - top - bottom;
    var maxValue = Math.max.apply(null, values.concat([1]));
    var svg = document.createElementNS(svgNs, "svg");
    svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    svg.setAttribute("class", "analyst-svg");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");

    var axis = document.createElementNS(svgNs, "line");
    axis.setAttribute("x1", String(left));
    axis.setAttribute("y1", String(top + plotHeight));
    axis.setAttribute("x2", String(width - right));
    axis.setAttribute("y2", String(top + plotHeight));
    axis.setAttribute("class", "analyst-axis");
    svg.appendChild(axis);

    var zero = document.createElementNS(svgNs, "text");
    zero.setAttribute("x", String(left - 6));
    zero.setAttribute("y", String(top + plotHeight));
    zero.setAttribute("text-anchor", "end");
    zero.setAttribute("class", "analyst-label");
    zero.textContent = "0";
    svg.appendChild(zero);

    var peak = document.createElementNS(svgNs, "text");
    peak.setAttribute("x", String(left - 6));
    peak.setAttribute("y", String(top + 8));
    peak.setAttribute("text-anchor", "end");
    peak.setAttribute("class", "analyst-label");
    peak.textContent = formatValue(maxValue, unit);
    svg.appendChild(peak);

    if (chart.type === "line" && labels.length > 1) {
      var points = [];
      labels.forEach(function (label, index) {
        var x = left + (plotWidth * index) / (labels.length - 1);
        var y = top + plotHeight - (values[index] / maxValue) * plotHeight;
        points.push(x.toFixed(1) + "," + y.toFixed(1));

        var dot = document.createElementNS(svgNs, "circle");
        dot.setAttribute("cx", x.toFixed(1));
        dot.setAttribute("cy", y.toFixed(1));
        dot.setAttribute("r", "4");
        dot.setAttribute("class", "analyst-dot");
        var dotTitle = document.createElementNS(svgNs, "title");
        dotTitle.textContent = label + ": " + formatValue(values[index], unit);
        dot.appendChild(dotTitle);
        svg.appendChild(dot);

        var valueLabel = document.createElementNS(svgNs, "text");
        valueLabel.setAttribute("x", x.toFixed(1));
        valueLabel.setAttribute("y", String(Math.max(12, y - 10)));
        valueLabel.setAttribute("text-anchor", "middle");
        valueLabel.setAttribute("class", "analyst-label");
        valueLabel.textContent = formatValue(values[index], unit);
        svg.appendChild(valueLabel);
      });
      var line = document.createElementNS(svgNs, "polyline");
      line.setAttribute("points", points.join(" "));
      line.setAttribute("class", "analyst-line");
      svg.appendChild(line);
      labels.forEach(function (label, index) {
        var x = left + (plotWidth * index) / (labels.length - 1);
        var text = document.createElementNS(svgNs, "text");
        text.setAttribute("x", x.toFixed(1));
        text.setAttribute("y", String(top + plotHeight + 18));
        text.setAttribute("text-anchor", "middle");
        text.setAttribute("class", "analyst-label");
        text.textContent = label.slice(0, 14);
        svg.appendChild(text);
      });
    } else {
      var slot = plotWidth / labels.length;
      var barWidth = Math.max(8, Math.min(54, slot * 0.64));
      labels.forEach(function (label, index) {
        var barHeight = Math.max(1, (values[index] / maxValue) * plotHeight);
        var x = left + slot * index + (slot - barWidth) / 2;
        var y = top + plotHeight - barHeight;
        var bar = document.createElementNS(svgNs, "rect");
        bar.setAttribute("x", x.toFixed(1));
        bar.setAttribute("y", y.toFixed(1));
        bar.setAttribute("width", barWidth.toFixed(1));
        bar.setAttribute("height", barHeight.toFixed(1));
        bar.setAttribute("rx", "3");
        bar.setAttribute("class", "analyst-bar");
        var title = document.createElementNS(svgNs, "title");
        title.textContent = label + ": " + formatValue(values[index], unit);
        bar.appendChild(title);
        svg.appendChild(bar);

        var valueText = document.createElementNS(svgNs, "text");
        valueText.setAttribute("x", (x + barWidth / 2).toFixed(1));
        valueText.setAttribute("y", String(Math.max(12, y - 6)));
        valueText.setAttribute("text-anchor", "middle");
        valueText.setAttribute("class", "analyst-label");
        valueText.textContent = formatValue(values[index], unit);
        svg.appendChild(valueText);

        var labelText = document.createElementNS(svgNs, "text");
        labelText.setAttribute("x", (x + barWidth / 2).toFixed(1));
        labelText.setAttribute("y", String(top + plotHeight + 18));
        labelText.setAttribute("text-anchor", "middle");
        labelText.setAttribute("class", "analyst-label");
        labelText.textContent = label.slice(0, 14);
        svg.appendChild(labelText);
      });
    }
    chartNode.appendChild(svg);

    if (tableNode) {
      var table = document.createElement("table");
      table.className = "data-table data-table--compact";
      var caption = document.createElement("caption");
      caption.className = "small muted";
      caption.textContent = "Chart values (public aggregate data)";
      table.appendChild(caption);
      var thead = document.createElement("thead");
      var headRow = document.createElement("tr");
      ["Group", "Value"].forEach(function (heading) {
        var th = document.createElement("th");
        th.scope = "col";
        th.textContent = heading;
        headRow.appendChild(th);
      });
      thead.appendChild(headRow);
      table.appendChild(thead);
      var tbody = document.createElement("tbody");
      labels.forEach(function (label, index) {
        var row = document.createElement("tr");
        var name = document.createElement("td");
        name.textContent = label;
        var value = document.createElement("td");
        value.style.textAlign = "right";
        value.textContent = formatValue(values[index], unit);
        row.appendChild(name);
        row.appendChild(value);
        tbody.appendChild(row);
      });
      table.appendChild(tbody);
      tableNode.appendChild(table);
    }
  }

  function askQuestion(question) {
    var text = String(question || "").trim();
    if (!text) {
      setStatus("Type a question about public report data.");
      return;
    }
    if (busy) return;
    busy = true;
    if (submitButton) submitButton.disabled = true;
    setStatus("Checking public aggregate data...");
    if (resultNode) resultNode.hidden = true;

    var body = new URLSearchParams();
    body.set("question", text);
    var token = csrfValue();
    if (token) body.set("csrfmiddlewaretoken", token);

    fetch(url, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        "X-CSRFToken": token
      },
      body: body.toString()
    })
      .then(function (response) {
        return parseJson(response).then(function (data) {
          return { ok: response.ok, data: data || {} };
        });
      })
      .then(function (result) {
        var data = result.data;
        if (!result.ok || data.success === false) {
          setStatus(data.error || "The analyst is unavailable right now. Please try again.");
          return;
        }
        if (resultNode) resultNode.hidden = false;
        if (answerNode) answerNode.textContent = String(data.answer || "");
        clearNode(chartNode);
        clearNode(tableNode);
        if (data.supported && data.chart) renderChart(data.chart);
        if (metaNode) {
          var bits = [String(data.note || "Based on public aggregate data only")];
          if (data.as_of) bits.push("as of " + String(data.as_of));
          if (data.intent_source) bits.push("mapped by " + String(data.intent_source));
          if (data.source) bits.push("wording " + String(data.source));
          metaNode.textContent = bits.join(" \u00b7 ");
        }
        setStatus(data.supported ? "Answer ready." : "Try one of the example questions.");
      })
      .catch(function () {
        setStatus("The analyst is unavailable right now. Please try again.");
      })
      .finally(function () {
        busy = false;
        if (submitButton) submitButton.disabled = false;
      });
  }

  if (form && input) {
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      askQuestion(input.value);
    });
  }
  Array.prototype.forEach.call(
    panel.querySelectorAll("[data-analyst-example]"),
    function (button) {
      button.addEventListener("click", function () {
        var example = button.getAttribute("data-analyst-example") || "";
        if (input) input.value = example;
        askQuestion(example);
      });
    }
  );
})();

(function () {
  var endpoint = "/api/translate/";
  var NOTICE = "Translation not available right now.";

  function csrfToken() {
    var input = document.querySelector('input[name="csrfmiddlewaretoken"]');
    if (input && input.value) return input.value;
    var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function postTranslate(payload) {
    var body = new URLSearchParams();
    Object.keys(payload).forEach(function (key) {
      if (payload[key] !== undefined && payload[key] !== null) {
        body.set(key, String(payload[key]));
      }
    });
    var token = csrfToken();
    if (token) body.set("csrfmiddlewaretoken", token);
    return fetch(endpoint, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest",
        "X-CSRFToken": token
      },
      body: body.toString()
    }).then(function (response) {
      return response
        .json()
        .catch(function () {
          return { success: false };
        })
        .then(function (data) {
          return { ok: response.ok, data: data || {} };
        });
    });
  }

  function showNotice(controls, message) {
    if (!controls) return;
    var label = controls.querySelector("[data-translation-label]");
    var toggle = controls.querySelector("[data-translation-toggle]");
    var notice = controls.querySelector("[data-translation-notice]");
    controls.hidden = false;
    if (label) label.hidden = true;
    if (toggle) {
      toggle.hidden = true;
      toggle.setAttribute("aria-pressed", "false");
    }
    if (notice) {
      notice.hidden = false;
      notice.textContent = message || NOTICE;
    }
  }

  function bindCommentToggle(scope, controls, body, sourceLabel, originalText, translatedText) {
    var label = controls.querySelector("[data-translation-label]");
    var toggle = controls.querySelector("[data-translation-toggle]");
    var notice = controls.querySelector("[data-translation-notice]");
    var showingTranslated = true;
    controls.hidden = false;
    if (notice) notice.hidden = true;
    if (label) {
      label.hidden = false;
      label.textContent = "Translated from " + sourceLabel;
    }
    if (toggle) {
      toggle.hidden = false;
      toggle.textContent = "Show original";
      toggle.setAttribute("aria-pressed", "true");
    }
    body.textContent = translatedText;
    if (toggle && !toggle.getAttribute("data-translation-bound")) {
      toggle.setAttribute("data-translation-bound", "1");
      toggle.addEventListener("click", function () {
        if (showingTranslated) {
          body.textContent = originalText;
          showingTranslated = false;
          toggle.textContent = "Show translation";
          toggle.setAttribute("aria-pressed", "false");
          if (label) label.textContent = "Showing original";
        } else {
          body.textContent = translatedText;
          showingTranslated = true;
          toggle.textContent = "Show original";
          toggle.setAttribute("aria-pressed", "true");
          if (label) label.textContent = "Translated from " + sourceLabel;
        }
      });
    }
  }

  function translateComment(scope, button) {
    var controls = scope.querySelector('[data-translation-controls="comment"]');
    var body = scope.querySelector('[data-translate-field="body"]');
    if (!controls || !body) return;
    var sourceLabel = scope.getAttribute("data-source-label") || "";
    var originalNode = scope.querySelector("[data-original-body]");
    var originalText = originalNode ? originalNode.textContent : body.textContent;
    if (button) {
      button.disabled = true;
      button.textContent = "Translating\u2026";
    }
    postTranslate({ comment_id: scope.getAttribute("data-comment-id") })
      .then(function (result) {
        var data = result.data || {};
        if (!result.ok || data.success === false) {
          showNotice(controls, NOTICE);
          return;
        }
        if (data.translated && data.text) {
          bindCommentToggle(
            scope,
            controls,
            body,
            data.source_label || sourceLabel,
            data.original || originalText,
            data.text
          );
          var wrap = button ? button.closest(".comment-translate") : null;
          if (wrap) wrap.hidden = true;
          else if (button) button.hidden = true;
        } else {
          showNotice(controls, data.notice || NOTICE);
        }
      })
      .catch(function () {
        showNotice(controls, NOTICE);
      })
      .finally(function () {
        if (button) {
          button.disabled = false;
          button.textContent = "Translate";
        }
      });
  }

  function bindReportToggle(scope, controls, data) {
    var titleNode = scope.querySelector('[data-translate-field="title"]');
    var descNode = scope.querySelector('[data-translate-field="description"]');
    var label = controls.querySelector("[data-translation-label]");
    var toggle = controls.querySelector("[data-translation-toggle]");
    var notice = controls.querySelector("[data-translation-notice]");
    var fields = data.fields || {};
    var originalTitle = titleNode ? titleNode.textContent : "";
    var originalDescription = descNode ? descNode.textContent : "";
    var translatedTitle = fields.title && fields.title.translated ? fields.title.text : null;
    var translatedDescription =
      fields.description && fields.description.translated ? fields.description.text : null;
    var sourceLabel = data.source_label || scope.getAttribute("data-source-label") || "";
    var showingTranslated = true;
    controls.hidden = false;
    if (notice) notice.hidden = true;
    if (label) {
      label.hidden = false;
      label.textContent = "Translated from " + sourceLabel;
    }
    if (toggle) {
      toggle.hidden = false;
      toggle.textContent = "Show original";
      toggle.setAttribute("aria-pressed", "true");
    }
    if (titleNode && translatedTitle !== null) titleNode.textContent = translatedTitle;
    if (descNode && translatedDescription !== null) {
      descNode.textContent = translatedDescription;
    }
    if (toggle && !toggle.getAttribute("data-translation-bound")) {
      toggle.setAttribute("data-translation-bound", "1");
      toggle.addEventListener("click", function () {
        if (showingTranslated) {
          if (titleNode) titleNode.textContent = originalTitle;
          if (descNode) descNode.textContent = originalDescription;
          showingTranslated = false;
          toggle.textContent = "Show translation";
          toggle.setAttribute("aria-pressed", "false");
          if (label) label.textContent = "Showing original";
        } else {
          if (titleNode && translatedTitle !== null) titleNode.textContent = translatedTitle;
          if (descNode && translatedDescription !== null) {
            descNode.textContent = translatedDescription;
          }
          showingTranslated = true;
          toggle.textContent = "Show original";
          toggle.setAttribute("aria-pressed", "true");
          if (label) label.textContent = "Translated from " + sourceLabel;
        }
      });
    }
  }

  function translateReport(scope) {
    var controls = scope.querySelector('[data-translation-controls="report"]');
    if (!controls) return;
    postTranslate({ report_id: scope.getAttribute("data-report-id") })
      .then(function (result) {
        var data = result.data || {};
        if (!result.ok || data.success === false) {
          showNotice(controls, NOTICE);
          return;
        }
        if (data.translated) {
          bindReportToggle(scope, controls, data);
        } else {
          showNotice(controls, data.notice || NOTICE);
        }
      })
      .catch(function () {
        showNotice(controls, NOTICE);
      });
  }

  var reportScope = document.querySelector('[data-translation-scope="report"]');
  if (reportScope && reportScope.getAttribute("data-auto-translate") === "1") {
    translateReport(reportScope);
  }

  Array.prototype.forEach.call(
    document.querySelectorAll('[data-translation-scope="comment"]'),
    function (scope) {
      var controls = scope.querySelector('[data-translation-controls="comment"]');
      var body = scope.querySelector('[data-translate-field="body"]');
      var sourceLabel = scope.getAttribute("data-source-label") || "";
      if (scope.getAttribute("data-translated") === "1" && controls && body) {
        var originalNode = scope.querySelector("[data-original-body]");
        var originalText = originalNode ? originalNode.textContent : body.textContent;
        bindCommentToggle(scope, controls, body, sourceLabel, originalText, body.textContent);
      } else if (scope.getAttribute("data-auto-translate") === "1") {
        translateComment(scope, null);
      }
      var button = scope.querySelector("[data-translate-comment]");
      if (button) {
        button.addEventListener("click", function () {
          translateComment(scope, button);
        });
      }
    }
  );

  var previewBtn = document.getElementById("previewTranslationBtn");
  var previewBox = document.getElementById("translationPreview");
  var previewText = document.getElementById("translationPreviewText");
  var previewNotice = document.getElementById("translationPreviewNotice");
  var commentText = document.getElementById("commentText");
  var translateCheck = document.getElementById("translateComment");
  var internalOnlyCheck = document.getElementById("internalOnly");
  var replyTranslationOptions = document.getElementById("replyTranslationOptions");

  function hidePreview() {
    if (previewBox) previewBox.hidden = true;
  }

  if (internalOnlyCheck) {
    internalOnlyCheck.addEventListener("change", function () {
      var internal = internalOnlyCheck.checked;
      if (replyTranslationOptions) replyTranslationOptions.hidden = internal;
      if (internal && translateCheck) translateCheck.checked = false;
      hidePreview();
    });
  }

  if (previewBtn) {
    if (commentText) commentText.addEventListener("input", hidePreview);
    if (translateCheck) translateCheck.addEventListener("change", hidePreview);
    previewBtn.addEventListener("click", function () {
      var text = commentText ? commentText.value.trim() : "";
      if (!text) {
        if (commentText) commentText.focus();
        hidePreview();
        return;
      }
      var url = previewBtn.getAttribute("data-url") || endpoint;
      var body = new URLSearchParams();
      body.set("action", "preview");
      body.set("text", text);
      if (internalOnlyCheck && internalOnlyCheck.checked) {
        body.set("internal_only", "1");
      }
      var token = csrfToken();
      if (token) body.set("csrfmiddlewaretoken", token);
      previewBtn.disabled = true;
      previewBtn.textContent = "Translating\u2026";
      fetch(url, {
        method: "POST",
        credentials: "same-origin",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
          "X-Requested-With": "XMLHttpRequest",
          "X-CSRFToken": token
        },
        body: body.toString()
      })
        .then(function (response) {
          return response
            .json()
            .catch(function () {
              return { success: false };
            })
            .then(function (data) {
              return { ok: response.ok, data: data || {} };
            });
        })
        .then(function (result) {
          if (!previewBox || !previewText || !previewNotice) return;
          var data = result.data || {};
          previewBox.hidden = false;
          previewText.textContent = data.text || text;
          if (!result.ok || data.success === false) {
            previewNotice.hidden = false;
            previewNotice.textContent = NOTICE;
          } else if (data.fallback || data.notice) {
            previewNotice.hidden = false;
            previewNotice.textContent = data.notice || NOTICE;
          } else {
            previewNotice.hidden = true;
          }
        })
        .catch(function () {
          if (!previewBox || !previewText || !previewNotice) return;
          previewBox.hidden = false;
          previewText.textContent = text;
          previewNotice.hidden = false;
          previewNotice.textContent = NOTICE;
        })
        .finally(function () {
          previewBtn.disabled = false;
          previewBtn.textContent = "Preview translation";
        });
    });
  }
})();
